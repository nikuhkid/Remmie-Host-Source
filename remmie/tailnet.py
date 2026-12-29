"""Read-only Tailscale discovery and per-peer ICE interface selection.

No account settings, Serve/Funnel routes, certificates or firewall rules are
changed here. Caddy obtains a certificate only when the enabled endpoint runs.
"""
import inspect
import ipaddress
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

MODES={"LAN / Public DNS":"public","LAN / Public + Tailscale":"both","Tailscale only":"tailscale"}
CGNAT=ipaddress.ip_network('100.64.0.0/10')


def hostname(value):
    if not isinstance(value,str) or len(value)>253:return False
    return bool(value.endswith('.ts.net') and len(value.split('.'))>=4 and all(
        re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',label) for label in value.split('.')))


def ipv4(value):
    try:address=ipaddress.ip_address(value)
    except (ValueError,TypeError):return False
    return address.version==4 and address in CGNAT


def primary_hostname(config):
    network=config['network']
    if network.get('mode','public')=='tailscale':
        value=network['tailscale_hostname'].lower()
        # Keep the supervisor's health identity on the normally trusted DNS
        # certificate even when the user configures/copies the numeric alias.
        return discover(network.get('tailscale_executable',''),expected=value).hostname if ipv4(value) else value
    from .local_network import uses_local,address
    return address(config) if uses_local(config) else network['hostname'].lower()


def executable(configured=''):
    candidate=Path(configured) if configured else Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Tailscale/tailscale.exe'
    if not candidate.is_absolute() or not candidate.is_file():
        raise ValueError('Choose the installed Tailscale executable in Network advanced settings')
    return candidate


@dataclass(frozen=True)
class Node:
    hostname:str
    address:str
    https_enabled:bool

    @classmethod
    def parse(cls,value):
        if not isinstance(value,dict) or value.get('BackendState')!='Running':
            raise ValueError('Tailscale is not connected on this PC')
        own=value.get('Self')
        if not isinstance(own,dict) or own.get('Online') is not True:
            raise ValueError('This PC is not online in Tailscale')
        name=own.get('DNSName','')
        if not isinstance(name,str):raise ValueError('Tailscale did not return a node DNS name')
        name=name.rstrip('.').lower()
        if not hostname(name):raise ValueError('A full Tailscale .ts.net node name is required')
        addresses=value.get('TailscaleIPs')
        if not isinstance(addresses,list):raise ValueError('Tailscale did not return its node addresses')
        selected=None
        for raw in addresses:
            try:address=ipaddress.ip_address(raw)
            except (ValueError,TypeError):continue
            if address.version==4 and address in CGNAT:selected=str(address);break
        if not selected:raise ValueError('This mode requires the PC\'s Tailscale IPv4 address')
        domains=value.get('CertDomains',[])
        enabled=isinstance(domains,list) and name in domains
        return cls(name,selected,enabled)


def discover(configured='',expected=None,*,require_https=True,run=subprocess.run):
    try:
        result=run([str(executable(configured)),'status','--json'],capture_output=True,text=True,
                   timeout=8,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.TimeoutExpired):
        raise ValueError('Could not read the local Tailscale daemon') from None
    if result.returncode or len(result.stdout)>4*1024*1024:
        raise ValueError('Could not read Tailscale status; check its local service and permissions')
    try:node=Node.parse(json.loads(result.stdout))
    except (json.JSONDecodeError,UnicodeError):raise ValueError('Tailscale returned invalid status') from None
    if expected and expected not in (node.hostname,node.address):
        raise ValueError('Saved Tailscale hostname or IP does not identify this PC; detect it again')
    if require_https and not node.https_enabled:
        raise ValueError('Enable HTTPS certificates in the Tailscale account before using this endpoint')
    if require_https:
        try:
            serving=run([str(executable(configured)),'serve','status','--json'],capture_output=True,text=True,
                        timeout=8,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except (OSError,subprocess.TimeoutExpired):
            raise ValueError('Could not check existing Tailscale Serve port ownership') from None
        if serving.returncode or len(serving.stdout)>4*1024*1024:
            raise ValueError('Could not check existing Tailscale Serve port ownership')
        try:ports=json.loads(serving.stdout).get('TCP',{})
        except (ValueError,AttributeError):raise ValueError('Tailscale Serve returned invalid status') from None
        if not isinstance(ports,dict):raise ValueError('Tailscale Serve returned invalid listener status')
        if '443' in ports:
            raise ValueError('Tailscale Serve already owns port 443; its existing service was left unchanged')
    return node


def bind_peer(peer,address,*,allow_loopback=False):
    """Limit every ICE gatherer to one address; never patch global aioice state.

    aiortc has no public local-interface selector. This small adapter checks the
    installed aioice API and fails closed if it changes. Tests cover real owned
    loopback sockets as well as independent public/private peer instances.
    """
    selected=str(ipaddress.ip_address(address))
    transports={t.sender.transport.transport for t in peer.getTransceivers()}
    if peer.sctp:transports.add(peer.sctp.transport.transport)
    if not transports:raise RuntimeError('No WebRTC ICE transport is available for interface selection')
    count=0
    for transport in transports:
        gatherer=transport.iceGatherer;connection=getattr(gatherer,'_connection',None)
        method=getattr(connection,'get_component_candidates',None)
        if not callable(method) or not {'component','addresses','timeout'}<=set(inspect.signature(method).parameters):
            raise RuntimeError('This WebRTC runtime does not support safe interface selection')
        existing=getattr(connection,'_remmie_bind_address',None)
        if existing:
            if existing!=selected:raise RuntimeError('An active WebRTC interface cannot be changed')
            continue
        if getattr(connection,'_local_candidates_start',False):
            raise RuntimeError('WebRTC candidates were gathered before selecting the private interface')
        async def candidates(component,addresses,timeout=5,_method=method):
            if selected not in addresses and not (allow_loopback and ipaddress.ip_address(selected).is_loopback):
                raise RuntimeError('The selected private address is unavailable to WebRTC')
            return await _method(component=component,addresses=[selected],timeout=timeout)
        connection.get_component_candidates=candidates
        connection._remmie_bind_address=selected;count+=1
    return count
