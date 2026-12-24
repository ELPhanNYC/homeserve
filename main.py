from flask import Flask, Response, request, send_file, abort, render_template, jsonify
from flask_cors import CORS
import tempfile
import shutil
import os
import io
import zipfile
import uuid
import re
import logging
from logging.handlers import TimedRotatingFileHandler
from PIL import UnidentifiedImageError
from werkzeug.utils import secure_filename
from markupsafe import escape
from dotenv import load_dotenv
import services.audio_converter as convert
import services.image_formatter as format
import services.system_metrics as metrics
import services.log_reader as logs
import services.file_share as share
import services.file_preview as preview

# NSSM may start us from a different cwd, so load .env from next to this file
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# after load_dotenv: these read env vars at import time
import services.rtsp_config as rtsp
from services.camera_stream import CameraStream, BOUNDARY

app = Flask(__name__)
# The file share is left out of CORS: with it, any website open in a browser on
# the LAN could read and write shared files. Its writes use PUT, which browsers
# won't send cross-site without CORS approval.
CORS(app, resources={r"/(?!files).*": {}})

# NSSM discards stdout/stderr, so write errors (with tracebacks) to a file
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_RETENTION_DAYS = 7

# starts a fresh app.log at midnight; yesterday's becomes app.log.YYYY-MM-DD
# and anything older than LOG_RETENTION_DAYS (counting today) is deleted
_log_handler = TimedRotatingFileHandler(
    os.path.join(LOG_DIR, "app.log"),
    when="midnight",
    backupCount=LOG_RETENTION_DAYS - 1,
    encoding="utf-8",
)
_log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

# the dashboard and log viewer poll every 5s -- keep successful polls out of
# the file or they bury everything else
_POLLING_REQUEST = re.compile(r'"GET /(metrics|logs/files)[^"]*" 200 ')

class _SkipPolling(logging.Filter):
    def filter(self, record):
        return not _POLLING_REQUEST.search(record.getMessage())

_log_handler.addFilter(_SkipPolling())
app.logger.addHandler(_log_handler)
app.logger.setLevel(logging.INFO)
logging.getLogger("werkzeug").addHandler(_log_handler)

import sys, getpass, PIL
app.logger.info(
    "startup exe=%s cwd=%s user=%s file=%s pillow=%s temp=%s",
    sys.executable, os.getcwd(), getpass.getuser(), os.path.abspath(__file__),
    PIL.__version__, tempfile.gettempdir(),
)

@app.errorhandler(500)
def _log_500(e):
    original = getattr(e, "original_exception", None)
    if original is not None:
        app.logger.error("500 on %s %s", request.method, request.path,
                         exc_info=(type(original), original, original.__traceback__))
    else:
        # raised via abort(500, ...) -- the reason is in the description
        app.logger.error("500 on %s %s: %s", request.method, request.path, e.description)
    return e

def _cleanup(path):
    shutil.rmtree(path, ignore_errors=True)

def _send_then_cleanup(tmpdir, path, **kwargs):
    # send_file streams the file after the view returns, and Windows can't
    # delete an open file -- so remove the temp dir once the response closes
    response = send_file(path, **kwargs)
    # with passthrough on, werkzeug never calls response.close() (or our hook)
    response.direct_passthrough = False
    response.call_on_close(lambda: _cleanup(tmpdir))
    return response

# browsers request /favicon.ico on their own, e.g. for non-HTML responses
@app.route("/favicon.ico")
def favicon():
    return app.send_static_file("assets/homeserve-logo.ico")

@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")

@app.route("/metrics", methods=["GET"])
def system_metrics():
    response = jsonify(metrics.getMetrics())
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/password-generator", methods=["GET"])
def password_generator():
    return render_template("password-generator.html")

@app.route("/audio-converter", methods=["GET"])
def audio_converter():
    return render_template("audio-converter.html")

@app.route("/audio-download", methods=["POST"])
def audio_download():

    data = request.get_json()
    url = data.get("url") if data else None

    if not url:
        abort(400, "Missing URL")

    tmpdir = tempfile.mkdtemp()
    try:
        mp3_path = convert.convertToMp3(url, tmpdir, 192)
    except Exception as e:
        _cleanup(tmpdir)
        abort(500, f"Failed to process URL: {e}")

    return _send_then_cleanup(
        tmpdir,
        mp3_path,
        as_attachment=True,
        download_name=os.path.basename(mp3_path),
        mimetype="audio/mpeg"
    )

@app.route("/audio-download-bulk", methods=["POST"])
def audio_download_bulk():
    if "file" not in request.files:
        abort(400, "Missing .txt file")

    uploaded = request.files["file"]
    if not uploaded.filename.endswith(".txt"):
        abort(400, "File must be .txt")

    urls = [
        line.strip()
        for line in uploaded.read().decode("utf-8").splitlines()
        if line.strip()
    ]

    if not urls:
        abort(400, "No URLs found")

    tmpdir = tempfile.mkdtemp()
    mp3_dir = os.path.join(tmpdir, "mp3")
    os.makedirs(mp3_dir, exist_ok=True)

    mp3_files = []

    for url in urls:
        try:
            mp3_path = convert.convertToMp3(url, mp3_dir, 192)
            mp3_files.append(mp3_path)
        except Exception as e:
            app.logger.warning("Failed: %s -> %s", url, e)

    if not mp3_files:
        _cleanup(tmpdir)
        abort(500, "No files could be processed")

    zip_name = f"mp3_batch_{uuid.uuid4().hex}.zip"
    zip_path = os.path.join(tmpdir, zip_name)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for mp3 in mp3_files:
            zipf.write(mp3, arcname=os.path.basename(mp3))

    return _send_then_cleanup(
        tmpdir,
        zip_path,
        as_attachment=True,
        download_name="audios.zip",
        mimetype="application/zip"
    )
    
ACCEPTED_FORMATS = set(format.PIL_FORMATS)

@app.route("/format-image", methods=["GET", "POST"])
def format_image():
    if request.method == "GET":
        return render_template("format-image.html")

    uploads = [f for f in request.files.getlist("image") if f and f.filename]
    if not uploads:
        abort(400, "Missing image.")

    req_format = (request.form.get("format") or "").strip().lower()
    if not req_format:
        abort(400, "Missing conversion format.")
    if req_format not in ACCEPTED_FORMATS:
        abort(400, "Requested conversion format is not accepted.")

    zip_buf = io.BytesIO()
    used_names = set()

    with zipfile.ZipFile(zip_buf, "w") as z:
        for upload in uploads:
            try:
                data = format.formatImage(upload, req_format)
            except (UnidentifiedImageError, OSError):
                abort(400, f"Could not read {upload.filename} as an image.")

            stem = os.path.splitext(secure_filename(upload.filename))[0] or "image"
            name = f"{stem}.{req_format}"
            n = 1
            while name in used_names:
                name = f"{stem}_{n}.{req_format}"
                n += 1
            used_names.add(name)
            z.writestr(name, data)

    zip_buf.seek(0)
    return send_file(
        zip_buf,
        as_attachment=True,
        download_name="images.zip",
        mimetype="application/zip",
    )

# Built once at startup from .env; restart the app after editing camera settings
CAMERAS = {
    name: CameraStream(name, url, app.logger)
    for name, url in rtsp.getCameras().items()
}

@app.route("/cameras", methods=["GET"])
def cameras():
    # only names go to the browser -- the URLs contain credentials
    return render_template("cameras.html", cameras=list(CAMERAS))

@app.route("/cameras/<name>/stream", methods=["GET"])
def camera_stream(name):
    stream = CAMERAS.get(name)
    if stream is None:
        abort(404, "Unknown camera.")
    return Response(
        stream.frames(),
        mimetype=f"multipart/x-mixed-replace; boundary={BOUNDARY.decode()}",
        headers={"Cache-Control": "no-store"},
    )

@app.errorhandler(share.ShareError)
def _share_error(e):
    # same shape as abort() pages, which common.js reads the message from
    return f"<p>{escape(e.message)}</p>", e.status

@app.route("/files", methods=["GET"])
def files_page():
    return render_template("files.html", configured=share.isConfigured())

@app.route("/files/list", methods=["GET"])
def files_list():
    args = request.args
    listing = share.listFolder(
        args.get("path", ""),
        page=args.get("page", 1, type=int),
        per_page=args.get("per_page", 50, type=int),
        sort=args.get("sort", "name"),
        descending=args.get("order") == "desc",
    )
    for entry in listing["entries"]:
        entry["preview"] = None if entry["is_dir"] else preview.previewKind(entry["name"])
    response = jsonify(listing)
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/files/download", methods=["GET"])
def files_download():
    path = share.resolveFile(request.args.get("path", ""))
    # always an attachment: an uploaded .html must never run as a HomeServe page
    response = send_file(path, as_attachment=True, download_name=os.path.basename(path))
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

@app.route("/files/preview", methods=["GET"])
def files_preview():
    path = share.resolveFile(request.args.get("path", ""))
    kind = preview.previewKind(path)
    mimetype = preview.inlineType(path)
    if mimetype:
        # answers Range requests, which is what makes video seeking work
        response = send_file(path, mimetype=mimetype)
    elif kind == "text":
        text, truncated = preview.readText(path)
        response = Response(text, mimetype="text/plain")
        if truncated:
            response.headers["X-Truncated"] = "1"
    elif kind == "image":
        response = Response(preview.convertImage(path), mimetype="image/jpeg")
    else:
        abort(415, "That type of file can't be previewed.")

    response.headers["Cache-Control"] = "no-cache"
    # the type above is final: never let the browser guess something runnable
    response.headers["X-Content-Type-Options"] = "nosniff"
    # and keep other websites from embedding shared files
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    policy = "frame-ancestors 'self'"
    if kind != "pdf":  # sandboxing breaks the browser's PDF viewer
        # an SVG opened on its own can hold scripts; this stops them
        policy += "; sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src 'self'"
    response.headers["Content-Security-Policy"] = policy
    return response

@app.route("/files/thumbnail", methods=["GET"])
def files_thumbnail():
    path = share.resolveFile(request.args.get("path", ""))
    response = Response(preview.thumbnail(path), mimetype="image/jpeg")
    # the page adds the file's date as v, so a changed photo gets a new address
    response.headers["Cache-Control"] = (
        "private, max-age=2592000, immutable" if "v" in request.args else "no-cache")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    return response

@app.route("/files/upload", methods=["PUT"])
def files_upload():
    folder = request.args.get("path", "")
    name = share.saveUpload(folder, request.args.get("name", ""), request.stream, request.content_length)
    app.logger.info("file share: %s uploaded %r to %r", request.remote_addr, name, folder)
    return jsonify({"name": name}), 201

def _json_strings(*keys):
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Expected a JSON object.")
    return [str(data.get(k) or "") for k in keys]

@app.route("/files/rename", methods=["PUT"])
def files_rename():
    path, name = _json_strings("path", "name")
    name = share.renameItem(path, name)
    app.logger.info("file share: %s renamed %r to %r", request.remote_addr, path, name)
    return jsonify({"name": name})

@app.route("/files/trash", methods=["GET"])
def files_trash_list():
    response = jsonify(share.listTrash(
        page=request.args.get("page", 1, type=int),
        per_page=request.args.get("per_page", 50, type=int),
    ))
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/files/trash", methods=["PUT"])
def files_trash():
    path, = _json_strings("path")
    trash_id = share.trashItem(path)
    app.logger.info("file share: %s trashed %r", request.remote_addr, path)
    return jsonify({"id": trash_id})

@app.route("/files/restore", methods=["PUT"])
def files_restore():
    trash_id, = _json_strings("id")
    path = share.restoreItem(trash_id)
    app.logger.info("file share: %s restored %r", request.remote_addr, path)
    return jsonify({"path": path})

@app.route("/files/move", methods=["PUT"])
def files_move():
    path, to = _json_strings("path", "to")
    share.moveItem(path, to)
    app.logger.info("file share: %s moved %r to %r", request.remote_addr, path, to)
    return "", 204

@app.route("/files/folder", methods=["PUT"])
def files_folder():
    path, name = _json_strings("path", "name")
    return jsonify({"name": share.makeFolder(path, name)}), 201

@app.route("/logs", methods=["GET"])
def logs_page():
    return render_template("logs.html", retention_days=LOG_RETENTION_DAYS)

@app.route("/logs/files", methods=["GET"])
def log_files():
    response = jsonify(logs.listLogs(LOG_DIR))
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/logs/files/<name>", methods=["GET"])
def log_file(name):
    path = logs.resolveLog(LOG_DIR, name)
    if path is None:
        abort(404, "Unknown log file.")
    max_lines = min(max(request.args.get("lines", 1000, type=int), 1), 20000)
    response = jsonify({"name": name, **logs.tailLog(path, max_lines)})
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/logs/files/<name>/download", methods=["GET"])
def log_download(name):
    path = logs.resolveLog(LOG_DIR, name)
    if path is None:
        abort(404, "Unknown log file.")
    return send_file(path, as_attachment=True, download_name=name, mimetype="text/plain")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)
