import asyncio
import hmac
import os
import re
import secrets
import sys
import time
from urllib.parse import quote
from contextlib import suppress
from pathlib import Path

from aiohttp import web

from .session import SessionError


FILE_LIMIT = 2**53 - 1  # Largest byte count representable exactly by the browser protocol.
CHUNK = 64 * 1024


async def pace(session, size):
    from .profiles import PROFILES,files_allowed
    if not files_allowed(getattr(session,'profile','general')):
        raise SessionError('File transfer is disabled in Gaming and Media modes.',403)
    policy=getattr(session.manager,"policy",None) if hasattr(session,"manager") else None
    if not policy:return
    limit=min(policy["files"].get("transfer_mbps",50),PROFILES.get(getattr(session,"profile","general"),PROFILES["general"])["transfer_mbps"])
    now=time.monotonic()
    deadline=max(now-.05,getattr(session,"transfer_deadline",now))+size*8/(limit*1_000_000)
    session.transfer_deadline=deadline
    if deadline>now:await asyncio.sleep(deadline-now)


async def disk_io(function, *args):
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Finish the bounded disk call before the owner closes its handle.
        with suppress(Exception):
            await task
        raise


def safe_name(value):
    if (not isinstance(value, str) or not value or len(value) > 180
            or value in (".", "..") or value[-1] in " ."
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
            or value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}):
        raise SessionError("Use a plain Windows filename, without folders or reserved characters.", 400)
    return value


async def choose_file():
    # A separate process lets disconnect/cancel close only our own picker.
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "remmie.file_picker", stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=0x08000000 if sys.platform == "win32" else 0,
    )
    try:
        output, _ = await process.communicate()
        if process.returncode:
            raise SessionError("The host could not open the file picker.", 503)
        return Path(os.fsdecode(output.strip())) if output.strip() else None
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()


class FileService:
    def __init__(self, inbox=None, picker=choose_file, uploads=True, downloads=True, limit=FILE_LIMIT):
        self.inbox = Path(inbox) if inbox else Path.home() / "Downloads" / "Remmie"
        self.picker = picker
        self.uploads, self.downloads, self.limit = uploads, downloads, limit

    def owner(self, host, request):
        if getattr(host,"desktop_locked",lambda:False)():
            raise SessionError("File transfer is unavailable on the Windows sign-in or secure desktop.",403)
        session = host.active
        authorization = request.headers.get("Authorization", "")
        if (not session or not session.authenticated or session.close_task or not session.file_token
                or not hmac.compare_digest(authorization.encode(), ("Bearer " + session.file_token).encode())):
            raise SessionError("Reconnect to the host before transferring files.", 401)
        from .profiles import files_allowed
        if not files_allowed(getattr(session,'profile','general')):
            raise SessionError('File transfer is disabled in Gaming and Media modes.',403)
        return session

    def routes(self, app, host, read_json):
        async def operation(request, action, session=None):
            session = session or self.owner(host, request)
            from .profiles import files_allowed
            if not files_allowed(getattr(session,'profile','general')):
                raise SessionError('File transfer is disabled in Gaming and Media modes.',403)
            task = asyncio.current_task()
            if session.file_tasks:
                raise SessionError("A file operation is already running.", 409)
            session.file_tasks.add(task)
            try:
                return await action(session, request)
            except OSError:
                raise SessionError("The host could not read or write that file. Check permissions and available disk space.", 422) from None
            finally:
                session.file_tasks.discard(task)

        async def upload(session, request):
            if not self.uploads or not getattr(session,"permissions",{}).get("uploads",True):
                raise SessionError("Uploads are disabled by the host.",403)
            ticket = session.upload_ticket
            session.upload_ticket = None
            if not ticket or request.match_info["id"] != ticket["id"]:
                raise SessionError("Choose the upload again.", 404)
            if request.content_length != ticket["size"]:
                raise SessionError("Upload size does not match the selected file.", 400)
            self.inbox.mkdir(parents=True, exist_ok=True)
            partial = self.inbox / (".remmie-" + secrets.token_hex(16) + ".part")
            handle = partial.open("xb")
            try:
                count = 0
                async for block in request.content.iter_chunked(CHUNK):
                    self.owner(host, request)
                    if not getattr(session,"permissions",{}).get("uploads",True):raise SessionError("Uploads revoked for this viewer",403)
                    count += len(block)
                    if count > ticket["size"]:
                        raise SessionError("Upload exceeds its declared size.", 400)
                    await disk_io(handle.write, block)
                    await pace(session,len(block))
                if count != ticket["size"]:
                    raise SessionError("The upload was incomplete.", 400)
                handle.close()
                self.owner(host, request)
                original = Path(ticket["name"])
                for index in range(10000):
                    name = original.name if not index else f"{original.stem} ({index}){original.suffix}"
                    target = self.inbox / name
                    try:
                        # Hard-link publication is atomic and never overwrites an existing file.
                        os.link(partial, target)
                        break
                    except FileExistsError:
                        continue
                else:
                    raise SessionError("Too many files with that name already exist.", 409)
                return web.json_response({"name": name, "size": count, "folder": str(self.inbox)})
            finally:
                handle.close()
                with suppress(FileNotFoundError):
                    partial.unlink()

        async def begin_upload(request):
            session = self.owner(host, request)
            if not self.uploads or not getattr(session,"permissions",{}).get("uploads",True):
                raise SessionError("Uploads are disabled by the host.",403)
            payload = await read_json(request)
            if not isinstance(payload, dict):
                raise SessionError("Expected file metadata.", 400)
            name = safe_name(payload.get("name"))
            size = payload.get("size")
            if type(size) is not int or not 0 <= size <= self.limit:
                raise SessionError("File exceeds the host's configured size limit.", 400)
            session.upload_ticket = {"id": secrets.token_hex(16), "name": name, "size": size}
            return web.json_response(session.upload_ticket)

        async def pick(session, request):
            if not self.downloads or not getattr(session,"permissions",{}).get("downloads",True):
                raise SessionError("Downloads are disabled by the host.",403)
            session.download_ticket = None
            session.native_download = None
            path = await self.picker()
            self.owner(host, request)
            if path is None:
                return web.json_response({"cancelled": True})
            info = path.stat()
            if not path.is_file() or info.st_size > self.limit:
                raise SessionError("Choose a regular file at most 16 GiB.", 400)
            session.download_ticket = {"id": secrets.token_hex(16), "path": path,
                                       "size": info.st_size, "mtime": info.st_mtime_ns}
            return web.json_response({"id": session.download_ticket["id"], "name": path.name,
                                      "size": info.st_size})

        def check_session(session):
            if getattr(host,"desktop_locked",lambda:False)():
                raise SessionError("File transfer paused on the Windows secure desktop.",403)
            if host.active is not session or not session.authenticated or session.close_task or not session.file_token:
                raise SessionError("The download session ended. Reconnect to the host.", 401)

        async def browser_ticket(request):
            session = self.owner(host, request)
            if not self.downloads or not getattr(session,"permissions",{}).get("downloads",True):
                raise SessionError("Downloads are disabled by the host.",403)
            if session.file_tasks:
                raise SessionError("A file operation is already running.", 409)
            payload = await read_json(request)
            ticket = session.download_ticket
            if not ticket or not isinstance(payload, dict) or payload.get("id") != ticket["id"]:
                raise SessionError("Choose the file on the host again.", 404)
            info = ticket["path"].stat()
            if (info.st_size, info.st_mtime_ns) != (ticket["size"], ticket["mtime"]):
                raise SessionError("The file changed. Choose it again.", 409)
            grant = secrets.token_urlsafe(32)
            session.native_download = {"id": grant, "expires": time.monotonic() + 60, "ticket": ticket.copy()}
            return web.json_response({"path": "files/browser-download/" + grant})

        async def download(session, request, native_ticket=None):
            if not self.downloads or not getattr(session,"permissions",{}).get("downloads",True):
                raise SessionError("Downloads are disabled by the host.",403)
            ticket = native_ticket or session.download_ticket
            if not ticket or (native_ticket is None and request.match_info["id"] != ticket["id"]):
                raise SessionError("Choose the file on the host again.", 404)
            with ticket["path"].open("rb") as handle:
                info = os.fstat(handle.fileno())
                if (info.st_size, info.st_mtime_ns) != (ticket["size"], ticket["mtime"]):
                    raise SessionError("The file changed. Choose it again.", 409)
                response = web.StreamResponse(headers={"Content-Type": "application/octet-stream",
                    "Content-Length": str(info.st_size), "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                    "Content-Disposition": "attachment; filename=\"download\"; filename*=UTF-8''" + quote(ticket["path"].name, safe="")})
                await response.prepare(request)
                while block := await disk_io(handle.read, CHUNK):
                    check_session(session)
                    if not getattr(session,"permissions",{}).get("downloads",True):raise SessionError("Downloads revoked for this viewer",403)
                    if native_ticket is None:
                        self.owner(host, request)
                    await response.write(block)
                    await pace(session,len(block))
                await response.write_eof()
                return response

        async def put(request):
            return await operation(request, upload)

        async def select(request):
            return await operation(request, pick)

        async def get(request):
            return await operation(request, download)

        async def browser_get(request):
            session = host.active
            grant = getattr(session, "native_download", None)
            if (not grant or not hmac.compare_digest(request.match_info["id"].encode(), grant["id"].encode())
                    or time.monotonic() > grant["expires"]):
                raise SessionError("Download link expired. Start the download again in Remmie.", 404)
            check_session(session)
            session.native_download = None  # One use; this is not the session credential.
            async def action(owner, req):
                return await download(owner, req, grant["ticket"])
            return await operation(request, action, session)

        async def cancel(request):
            session = self.owner(host, request)
            tasks = tuple(session.file_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            session.upload_ticket = None
            session.native_download = None
            return web.json_response({"cancelled": True})

        app.router.add_post("/api/files/upload", begin_upload)
        app.router.add_put("/api/files/upload/{id}", put)
        app.router.add_post("/api/files/pick", select)
        app.router.add_get("/api/files/download/{id}", get)
        app.router.add_post("/api/files/cancel", cancel)
        app.router.add_post("/api/files/browser-download", browser_ticket)
        app.router.add_get("/api/files/browser-download/{id}", browser_get)
