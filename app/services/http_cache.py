"""MARSOUD-REALTIME-SPEED-01 (Abdelhamid 2026-12-18) — ETag/304 for
semi-static API GETs (options, stages, members, legal, /me).

The payload is still computed server-side, but a matching
If-None-Match returns an empty 304 instead of re-sending the body —
the mobile app polls/reopens these surfaces constantly. Private +
must-revalidate: never shared-cache tenant data.
"""
import hashlib
import json

from flask import jsonify, make_response, request


def etag_jsonify(payload, max_age=60):
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      default=str).encode("utf-8")
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    inm = request.headers.get("If-None-Match", "")
    if etag in [tag.strip() for tag in inm.split(",")]:
        resp = make_response("", 304)
    else:
        resp = jsonify(payload)
    resp.headers["ETag"] = etag
    resp.headers["Cache-Control"] = (
        f"private, max-age={int(max_age)}, must-revalidate")
    return resp
