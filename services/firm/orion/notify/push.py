"""Web push: trade alerts to phones and browsers that turned them on (Orion installed to the Home Screen on iOS).

The VAPID key pair is generated on first use and kept in the database. Sends run on a background thread so a slow
push service never delays the trading loop; subscriptions the push service reports gone (404/410) are removed.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
from typing import Any

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02
from pywebpush import WebPushException, webpush
from sqlalchemy import Engine, text

log = logging.getLogger(__name__)
_lock = threading.Lock()


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Pusher:
    def __init__(self, engine: Engine, subject: str = "https://github.com/fagom/orion"):
        self.engine = engine
        self.subject = subject
        self._vapid: tuple[Vapid02, str] | None = None

    # ---------------------------------------------------------------- keys
    def _keys(self) -> tuple[Vapid02, str]:
        with _lock:
            if self._vapid is None:
                with self.engine.begin() as c:
                    row = c.execute(text("select private_pem, public_key from push_vapid where id = 1")).first()
                    if row is None:
                        v = Vapid02()
                        v.generate_keys()
                        pem = v.private_pem().decode()
                        pub = _b64url(v.public_key.public_bytes(serialization.Encoding.X962,
                                                                serialization.PublicFormat.UncompressedPoint))
                        c.execute(text("insert into push_vapid (id, private_pem, public_key) values (1, :p, :k) "
                                       "on conflict (id) do nothing"), {"p": pem, "k": pub})
                        row = c.execute(text("select private_pem, public_key from push_vapid where id = 1")).first()
                self._vapid = (Vapid02.from_pem(row[0].encode()), row[1])
            return self._vapid

    def public_key(self) -> str:
        return self._keys()[1]

    # ------------------------------------------------------- subscriptions
    def subscribe(self, sub: dict[str, Any], label: str | None) -> None:
        with self.engine.begin() as c:
            c.execute(text("""
                insert into push_subscriptions (endpoint, p256dh, auth, label) values (:e, :p, :a, :l)
                on conflict (endpoint) do update set p256dh = excluded.p256dh, auth = excluded.auth,
                    label = excluded.label, failures = 0
            """), {"e": sub["endpoint"], "p": sub["keys"]["p256dh"], "a": sub["keys"]["auth"], "l": label})

    def unsubscribe(self, endpoint: str | None = None, sub_id: str | None = None) -> int:
        with self.engine.begin() as c:
            if sub_id:
                return c.execute(text("delete from push_subscriptions where id = cast(:i as uuid)"), {"i": sub_id}).rowcount
            return c.execute(text("delete from push_subscriptions where endpoint = :e"), {"e": endpoint}).rowcount

    def devices(self) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(text(
                "select id, label, created_at, last_sent_at, failures, endpoint from push_subscriptions "
                "order by created_at desc")).mappings()]

    # ---------------------------------------------------------------- send
    def send(self, title: str, body: str, url: str = "/", tag: str | None = None, *, wait: bool = False) -> None:
        payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag})
        t = threading.Thread(target=self._send_all, args=(payload,), daemon=True, name="push")
        t.start()
        if wait:
            t.join(timeout=30)

    def _send_all(self, payload: str) -> None:
        try:
            vapid, _ = self._keys()
            with self.engine.connect() as c:
                subs = list(c.execute(text("select id, endpoint, p256dh, auth from push_subscriptions")).mappings())
        except Exception:
            log.exception("push: could not load subscriptions")
            return
        for s in subs:
            info = {"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}}
            try:
                webpush(info, payload, vapid_private_key=vapid, vapid_claims={"sub": self.subject}, ttl=3600,
                        timeout=10, headers={"Urgency": "high"})
                sql, params = "update push_subscriptions set last_sent_at = now(), failures = 0 where id = :i", {}
            except WebPushException as e:
                code = getattr(e.response, "status_code", None)
                log.warning("push to %s failed: %s", s["endpoint"][:40], code or e)
                sql = ("delete from push_subscriptions where id = :i" if code in (404, 410)
                       else "update push_subscriptions set failures = failures + 1 where id = :i")
                params = {}
            except Exception as e:  # network errors etc.
                log.warning("push failed: %s", e)
                sql, params = "update push_subscriptions set failures = failures + 1 where id = :i", {}
            with self.engine.begin() as c:
                c.execute(text(sql), {"i": s["id"], **params})
