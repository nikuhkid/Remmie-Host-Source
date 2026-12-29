import argparse
import asyncio
import getpass
import json
import logging
import os
import re
import secrets
import socket
import ssl
import subprocess
import time
from contextlib import suppress
from pathlib import Path

from aiohttp import web

from .session import DesktopHost, Password
from .signaling import local_app, validate_ice_servers


LOG = logging.getLogger(__name__)
LEASE_SECONDS = 1800
VIEWER_ORIGIN = "https://nikuhkid.github.io"
STUN = [{"urls": "stun:stun.cloudflare.com:3478"}]


class MappingConflict(RuntimeError):
    pass


def discover_gateway():
    import miniupnpc

    gateway = miniupnpc.UPnP()
    gateway.discoverdelay = 1200
    try:
        gateway.discover()
        gateway.selectigd()
    except Exception as error:
        raise RuntimeError(f"UPnP inspection failed: {error}") from error
    return gateway


def reclaim_stale_mapping(gateway, existing, state):
    from .winprocess import is_running

    try:
        record = json.loads((state / "runtime.local.json").read_text(encoding="utf-8"))
        instance = record["instance"]
        expected = (record["lan_address"], 443, record["mapping_description"])
        if (not isinstance(instance, str) or not re.fullmatch(r"[a-f0-9]{12}", instance)
                or record["mapping_description"] != "Remmie HTTPS " + instance
                or record["lan_address"] != gateway.lanaddr or existing[:3] != expected):
            return False
        for key in ("host", "caddy"):
            owner = record[key]
            if (not isinstance(owner, dict) or type(owner.get("pid")) is not int
                    or owner["pid"] <= 0 or type(owner.get("created")) is not int
                    or owner["created"] <= 0 or not isinstance(owner.get("image"), str)
                    or not owner["image"] or is_running(owner, strict=True)):
                return False
        # Re-read immediately before deletion; never replace another owner's mapping.
        current = gateway.getspecificportmapping(443, "TCP")
        if not current or current[:3] != expected:
            return False
        if not gateway.deleteportmapping(443, "TCP"):
            raise RuntimeError("The router refused removal of Remmie's stale mapping")
        LOG.info("Removed a verified stale Remmie mapping; its owning processes have exited")
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def inspect_gateway(hostname, state=None):
    addresses = socket.gethostbyname_ex(hostname)[2]
    gateway = discover_gateway()
    external = gateway.externalipaddress()
    existing = gateway.getspecificportmapping(443, "TCP")
    if external not in addresses:
        raise RuntimeError(f"DDNS resolves to {addresses}, but the router reports {external}")
    if existing is not None and not (state and reclaim_stale_mapping(gateway, existing, state)):
        raise RuntimeError("TCP 443 already has a router mapping. Remmie will not replace it.")
    LOG.info("DNS and router agree on %s; TCP 443 is available", external)
    return gateway


def set_mapping(gateway, description, *, renew=False):
    current = gateway.getspecificportmapping(443, "TCP")
    expected = (gateway.lanaddr, 443, description)
    if current is not None and (not renew or current[:3] != expected):
        raise MappingConflict("TCP 443 belongs to another mapping. Remmie will not replace it.")
    if not gateway.addportmapping(
        443, "TCP", gateway.lanaddr, 443, description, "", LEASE_SECONDS,
    ):
        raise RuntimeError("The router refused the temporary HTTPS mapping")
    applied = gateway.getspecificportmapping(443, "TCP")
    if applied is None or applied[:3] != expected:
        raise RuntimeError("The router did not confirm Remmie's HTTPS mapping")
    if not 0 < int(applied[4]) <= LEASE_SECONDS:
        raise RuntimeError("The router did not confirm a lease of 30 minutes or less")


def remove_mapping(gateway, description):
    current = gateway.getspecificportmapping(443, "TCP")
    if current and current[:3] == (gateway.lanaddr, 443, description):
        gateway.deleteportmapping(443, "TCP")
        LOG.info("Removed Remmie's HTTPS router mapping")


async def renew_mapping(gateway, description):
    delay = LEASE_SECONDS // 3
    failures = 0
    address = gateway.lanaddr
    while True:
        await asyncio.sleep(delay)
        try:
            if failures:
                candidate = await router_call(discover_gateway)
                if candidate.lanaddr != address:
                    raise MappingConflict("The host LAN address changed. HTTPS must bind to the new address.")
                gateway = candidate
            await router_call(set_mapping, gateway, description, renew=True)
        except MappingConflict:
            raise
        except Exception as error:
            failures += 1
            delay = min(60, 5 * 2 ** min(failures - 1, 4))
            LOG.warning("UPnP renewal unavailable: %s; retrying in %s seconds", error, delay)
        else:
            if failures:
                LOG.info("UPnP mapping recovered after %s failed attempts", failures)
            failures = 0
            delay = LEASE_SECONDS // 3


async def router_call(function, *args, **kwargs):
    operation = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(operation)
    except asyncio.CancelledError:
        # A native SOAP call cannot be cancelled. Finish it before mapping cleanup.
        with suppress(Exception):
            await operation
        raise


def caddyfile(hostname, address, backend, storage, *, tailnet=None, public=True,local_address=None):
    root = json.dumps(storage.as_posix())
    acme='    acme_ca https://acme-v02.api.letsencrypt.org/directory\n' if public else ''
    trust='    skip_install_trust\n' if local_address or tailnet else ''
    global_options = f"""{{
    admin off
    persist_config off
    auto_https disable_redirects
{acme.rstrip()}
{trust.rstrip()}
    storage file_system {{
        root {root}
    }}
}}
"""
    sites=[]
    if local_address and (not tailnet or local_address!=tailnet.address):sites.append(f"""https://{local_address} {{
    bind {local_address}
    tls internal
    reverse_proxy {backend} {{
        header_up Host {backend}
        header_up X-Remmie-Access local
    }}
}}
""")
    if public:sites.append(f"""{hostname} {{
    bind {address}
    tls {{
        issuer acme {{
            disable_http_challenge
        }}
    }}
    reverse_proxy {backend} {{
        header_up Host {backend}
        header_up X-Remmie-Access public
    }}
}}
""")
    if tailnet:sites.append(f"""{tailnet.hostname} {{
    bind {tailnet.address}
    tls {{
        get_certificate tailscale
    }}
    reverse_proxy {backend} {{
        header_up Host {backend}
        header_up X-Remmie-Access tailscale
        header_up X-Remmie-Endpoint hostname
    }}
}}
https://{tailnet.address} {{
    bind {tailnet.address}
    tls internal
    reverse_proxy {backend} {{
        header_up Host {backend}
        header_up X-Remmie-Access tailscale
        header_up X-Remmie-Endpoint ip
    }}
}}
""")
    if not sites:raise ValueError('No HTTPS endpoint was selected')
    return global_options+''.join(sites)


async def caddy_output(process, log_file):
    with log_file.open("a", encoding="utf-8") as output:
        async for raw in process.stdout:
            line = raw.decode("utf-8", errors="replace")
            output.write(line)
            output.flush()
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("level") == "error":
                LOG.error("HTTPS: %s", message.get("msg", "See caddy.log"))


async def wait_for_https(hostname, address, process,*,trust_root=None):
    context = ssl.create_default_context()
    async with asyncio.timeout(120):
        while True:
            if process.returncode is not None:
                raise RuntimeError("Caddy exited. Check direct.local/caddy.log")
            writer = None
            try:
                if trust_root:context.load_verify_locations(cafile=str(trust_root))
                async with asyncio.timeout(3):
                    reader, writer = await asyncio.open_connection(
                        address, 443, ssl=context, server_hostname=hostname,
                    )
                    writer.write(
                        f"GET /api/health HTTP/1.1\r\nHost: {hostname}\r\nConnection: close\r\n\r\n".encode()
                    )
                    await writer.drain()
                    reply = await reader.read()
                if reply.startswith(b"HTTP/1.1 200") and b'"service": "Remmie"' in reply:
                    return
            except (OSError, TimeoutError):
                pass
            finally:
                if writer:
                    writer.close()
                    with suppress(OSError):
                        await writer.wait_closed()
            await asyncio.sleep(2)


def write_runtime(state, data):
    temporary = state / f"runtime-{os.getpid()}.tmp"
    temporary.write_text(json.dumps(data), encoding="utf-8")
    for attempt in range(10):
        try:
            temporary.replace(state / "runtime.local.json")
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.02)


async def stop_requested(state, instance_id):
    request = state / f"stop-{instance_id}.request"
    while not request.exists():
        await asyncio.sleep(0.25)
    request.unlink(missing_ok=True)


async def run(hostname, executable, state, gateway, host, *, instance_id=None, tailnet=None,local_address=None):
    state.mkdir(parents=True, exist_ok=True)
    public_origin = f"https://{hostname}" if gateway is not None else None
    tailnet_origin = f"https://{tailnet.hostname}" if tailnet else None
    local_origin=f'https://{local_address}' if local_address else None
    host.network_modes=frozenset((['public'] if gateway is not None else [])+(['tailscale'] if tailnet else [])+(['local'] if local_address else []))
    host.default_network_mode='public' if gateway is not None else 'local' if local_address else 'tailscale'
    host.tailnet_address=tailnet.address if tailnet else None
    host.local_address=local_address
    tailnet_ip_origin=f'https://{tailnet.address}' if tailnet else None
    app = local_app(host, public_origin=public_origin, viewer_origin=VIEWER_ORIGIN,tailnet_origin=tailnet_origin,tailnet_ip_origin=tailnet_ip_origin,local_origin=local_origin)
    from .local_relay import install_routes, free_port, multiplex_config
    local_access = install_routes(app, host, hostname) if gateway is not None else None
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    process = None
    output = None
    renewal = None
    stopping = None
    monitoring = None
    relay_task = None
    process_wait = None
    description = ("Remmie HTTPS " + (instance_id or secrets.token_hex(6))) if gateway is not None else None
    runtime = None
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        backend = f"127.0.0.1:{runner.addresses[0][1]}"
        config = state / "Caddyfile"
        address=gateway.lanaddr if gateway is not None else local_address or tailnet.address
        config.write_text(caddyfile(hostname,address,backend,state/"certificates",tailnet=tailnet,public=gateway is not None,local_address=local_address),encoding="utf-8")
        adapted = subprocess.run(
            [str(executable), "adapt", "--config", str(config), "--adapter", "caddyfile"],
            capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if adapted.returncode:
            raise RuntimeError(f"Caddy configuration failed: {adapted.stderr.strip()}")
        json_config = state / "caddy.json"
        json_config.write_text(adapted.stdout, encoding="utf-8")
        relay_executable = executable.with_name('remmie-relay.exe')
        relay_config = state / 'caddy-relay.local.json'
        use_local_relay = False
        try:
            update = json.loads((executable.parent / 'runtime-update.json').read_text('utf-8'))
            use_local_relay = bool(local_access and relay_executable.is_file()
                                   and update.get('localRelayEnabled') is True)
            if use_local_relay:
                relay_config.write_text(json.dumps(multiplex_config(json.loads(adapted.stdout),
                    address=address, hostname=hostname, backend=backend, turn_port=free_port(),
                    secret=local_access.secret)), encoding='utf-8')
                validation = subprocess.run([str(relay_executable), 'validate', '--config', str(relay_config)],
                    capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=20)
                if validation.returncode: raise ValueError('Local relay configuration validation failed')
        except (OSError, ValueError, subprocess.TimeoutExpired):
            LOG.warning('Local relay unavailable; preserving the existing direct HTTPS listener')
            use_local_relay = False
        if instance_id:
            from .winprocess import process_identity

            runtime = {
                "instance": instance_id, "host": process_identity(os.getpid()),
                "mapping_description": description, "lan_address": address, "caddy": None,
                "network_modes":sorted(host.network_modes),"tailnet_address":host.tailnet_address,
                "health_url":f'https://{hostname}/api/health',
                "tailnet_ip_origin":tailnet_ip_origin,
            }
            write_runtime(state, runtime)
        if gateway is not None:
            set_mapping(gateway, description)
            LOG.info("UPnP TCP 443 → %s:443; lease %s seconds",gateway.lanaddr,LEASE_SECONDS)
            renewal=asyncio.create_task(renew_mapping(gateway,description))
        process = await asyncio.create_subprocess_exec(
            str(relay_executable if use_local_relay else executable), "run", "--config", str(relay_config if use_local_relay else json_config),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if runtime:
            runtime["caddy"] = process_identity(process.pid)
            write_runtime(state, runtime)
        output = asyncio.create_task(caddy_output(process, state / "caddy.log"))
        LOG.info("Waiting for HTTPS for %s", hostname)
        try:
            if local_address:
                from .local_network import ca_file
                await wait_for_https(hostname,address,process,trust_root=ca_file(state))
            else:await wait_for_https(hostname,address,process)
        except (TimeoutError, RuntimeError):
            if use_local_relay:
                if process.returncode is None:
                    process.terminate()
                await process.wait()
                await output
                use_local_relay = False
                LOG.warning('Local relay failed readiness; restarting the original direct HTTPS listener')
                process = await asyncio.create_subprocess_exec(str(executable), 'run', '--config', str(json_config),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                output = asyncio.create_task(caddy_output(process, state / 'caddy.log'))
                if runtime:
                    runtime['caddy'] = process_identity(process.pid)
                    write_runtime(state, runtime)
                await wait_for_https(hostname, address, process)
            else:
                raise RuntimeError(
                    "HTTPS is not ready. Check Windows Firewall, incoming TCP 443, and direct.local/caddy.log"
                ) from None
        if local_access and use_local_relay:
            local_access.ready = True
            host.local_relay_ready = True
            host.network_modes = host.network_modes | {'relay'}
        primary_origin=public_origin or local_origin or tailnet_origin
        LOG.info("HTTPS ready: %s/api/health",primary_origin)
        print(f"Browser viewer: {VIEWER_ORIGIN}/Remmie/\nHosted viewer: {primary_origin}/",flush=True)
        if tailnet:
            print(f"Tailscale viewer: {tailnet_origin}/\nTailscale IP viewer: {tailnet_ip_origin}/ (trust this host's exported private HTTPS certificate first)",flush=True)
        print("Press Ctrl+C to stop sharing.",flush=True)
        if instance_id:
            from .host_runtime import monitor
            monitoring = asyncio.create_task(monitor(host,state,instance_id))
        from .relay_agent import load_config, run_agent
        try: relay_config = load_config(state.parent / 'app.local/relay.local.json')
        except (OSError, ValueError):
            LOG.error('Relay configuration is invalid; existing connection paths remain available')
            relay_config = None
        if relay_config and not local_address:
            host.network_modes = host.network_modes | {'relay'}
            relay_task = asyncio.create_task(run_agent(host, relay_config))
        process_wait = asyncio.create_task(process.wait())
        tasks = [process_wait]+([renewal] if renewal else [])
        if instance_id:
            stopping = asyncio.create_task(stop_requested(state, instance_id))
            tasks.append(stopping)
        finished, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if stopping in finished:
            LOG.info("Supervisor requested host shutdown")
            return
        for task in finished:
            task.result()
        raise RuntimeError("The HTTPS process or mapping renewal stopped")
    finally:
        try:
            if relay_task:
                relay_task.cancel()
                with suppress(asyncio.CancelledError): await relay_task
            if monitoring:
                monitoring.cancel()
                with suppress(asyncio.CancelledError):
                    await monitoring
            if stopping:
                stopping.cancel()
                with suppress(asyncio.CancelledError):
                    await stopping
            if renewal:
                renewal.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await renewal
            if process and process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                await process.wait()
            if process_wait:
                await process_wait
            if output:
                await output
        finally:
            try:
                await runner.cleanup()
            finally:
                try:
                    if gateway is not None:remove_mapping(gateway,description)
                except Exception:
                    LOG.exception("Mapping cleanup failed; its requested lease is %s seconds", LEASE_SECONDS)


def main():
    parser = argparse.ArgumentParser(description="Serve Remmie directly through DDNS and temporary UPnP HTTPS")
    parser.add_argument("hostname")
    parser.add_argument("--caddy", required=True, type=Path)
    parser.add_argument("--check", action="store_true", help="Inspect DNS and UPnP without opening a mapping")
    parser.add_argument("--ice-file", type=Path)
    parser.add_argument("--state-dir", type=Path, help="Local certificate and runtime state directory")
    parser.add_argument("--password-env", help="Read the password from this process environment variable")
    parser.add_argument("--config", type=Path, help="Validated host-app configuration")
    parser.add_argument("--instance-id", help=argparse.SUPPRESS)
    args = parser.parse_args()
    state = (args.state_dir or Path(__file__).resolve().parent.parent / "direct.local").resolve()
    state.mkdir(parents=True, exist_ok=True)
    handlers = [logging.StreamHandler()]
    if args.instance_id:
        import faulthandler

        file_log = logging.FileHandler(state / "host.log", encoding="utf-8")
        handlers.append(file_log)
        faulthandler.enable(file=file_log.stream)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    logging.getLogger("aioice").setLevel(logging.WARNING)
    try:
        hostname = args.hostname.lower()
        if len(hostname) > 253 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", hostname):
            raise ValueError("Use a DNS hostname without a scheme, port, or path")
        if args.instance_id and not re.fullmatch(r"[a-f0-9]{12}", args.instance_id):
            raise ValueError("Invalid supervisor instance identifier")
        executable = args.caddy.resolve(strict=True)
        config=None
        if args.config:
            from .host_config import load,validate
            from .tailnet import primary_hostname
            config=validate(load(args.config),ready=True)
            from .local_network import uses_local
            if uses_local(config):hostname=primary_hostname(config)
            elif primary_hostname(config)!=hostname:
                raise ValueError("Configuration hostname differs from the supervised endpoint")
        mode=config['network'].get('mode','public') if config else 'public'
        from .local_network import uses_local,address as private_address
        local=uses_local(config or {'network':{'mode':mode,'hostname':hostname}})
        local_address=private_address(config or {'network':{'hostname':hostname}}) if local else None
        if local_address:hostname=local_address
        tailnet=None
        if mode!='public':
            from .tailnet import discover
            try:tailnet=discover(config['network']['tailscale_executable'],config['network']['tailscale_hostname'])
            except ValueError as error:
                if mode=='tailscale':raise
                LOG.warning('Tailscale endpoint unavailable; keeping public hosting: %s',error)
        if args.check:
            if mode!='tailscale' and not local:inspect_gateway(hostname)
            if local:LOG.info('LAN HTTPS selected at %s; DNS and UPnP are not required',local_address)
            if tailnet:LOG.info('Tailscale node/HTTPS capability ready; no certificate requested')
            return
        servers = STUN
        if args.ice_file:
            config = json.loads(args.ice_file.read_text(encoding="utf-8"))
            servers = validate_ice_servers(config.get("iceServers") if isinstance(config, dict) else None)
        from .windows import WindowsCapture, WindowsInput, enable_physical_coordinates
        from .clipboard import WindowsClipboard

        enable_physical_coordinates()
        import msvcrt

        with (state / "run.lock").open("a+b") as lock:
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            gateway = inspect_gateway(hostname,state) if mode!='tailscale' and not local else None
            if config:
                password = Password.from_record(config["access"]["password_verifier"])
            elif args.password_env:
                value = os.environ.pop(args.password_env, None)
                if value is None:
                    raise ValueError("The requested password environment variable is missing")
            else:
                value = getpass.getpass("Set a Remmie password for this run: ")
            if not config:
                password = Password(value)
            from .files import FileService
            from .audio import WindowsLoopback
            if config:
                from .host_runtime import PolicyInput
                from .session import RESOLUTIONS
                video, files = config["video"],config["files"]
                width,height = RESOLUTIONS[video["resolution"]]
                audio_options={"device_id":config["sound"].get("device_id",""),"samples":config["sound"].get("packet_ms",20)*48}
                bridge=None
                if os.environ.get("REMMIE_DESKTOP_SESSION"):
                    from .service_bridge import DesktopBridge,BridgeCapture,bridge_input,SecureLoopback
                    bridge=DesktopBridge(os.environ["REMMIE_DESKTOP_SESSION"])
                    from .capture import AdaptiveCapture
                    capture=lambda:AdaptiveCapture(bridge,video["monitor"],width,height,video.get("capture_backend","auto"))
                    input_device=bridge_input(bridge)
                    audio_factory=lambda:SecureLoopback(bridge,**audio_options)
                else:
                    capture=lambda:WindowsCapture(video["monitor"],width,height)
                    input_device=WindowsInput()
                    audio_factory=lambda:WindowsLoopback(**audio_options)
                prelogin=os.environ.get("REMMIE_PRELOGIN")=="1"
                device = PolicyInput(input_device,**config["input"])
                host = DesktopHost(password, capture, device,
                    fps=video["fps"],ice_servers=config["network"]["ice_servers"],allow_input=True,
                    clipboard=WindowsClipboard() if config["clipboard"]["enabled"] and not prelogin else None,
                    files=FileService(files["inbox"],uploads=files["uploads"],downloads=files["downloads"],
                                      limit=(2**53-1) if files.get('unlimited',True) else files["limit_mib"]*1024**2)
                        if (files["uploads"] or files["downloads"]) and not prelogin else None,
                    audio_factory=audio_factory if config["sound"]["enabled"] and not prelogin else None,policy=config)
                host.desktop_locked=bridge.locked if bridge else lambda:False
            else:
                host = DesktopHost(password, lambda: WindowsCapture(1, 1280, 720), WindowsInput(),
                                   ice_servers=servers, clipboard=WindowsClipboard(), files=FileService(), audio_factory=WindowsLoopback)
            host.instance_id = args.instance_id
            host.config_path=args.config
            with suppress(KeyboardInterrupt):
                asyncio.run(run(hostname,executable,state,gateway,host,instance_id=args.instance_id,tailnet=tailnet,local_address=local_address))
    except (OSError, RuntimeError, ValueError) as error:
        LOG.error("Remmie stopped: %s", error)
        parser.exit(1, f"Remmie: {error}\n")


if __name__ == "__main__":
    main()
