"""Item / BOM / Manufacturing Plan -> KGGK: one module, one target, one flow.

Everything that leaves this site for KGGK goes through here. There are four ways in:

* an Item or BOM is saved                  -> ``item_on_update`` / ``bom_on_update``
* a Manufacturing Plan is submitted        -> ``on_submit`` (its subcontracting rows)
* the hourly reconciler finds drift        -> ``reconcile_changes``
* somebody presses a button                -> ``start_prefill`` / ``retry_log``

All four funnel into ``enqueue_sync`` and then ``sync_records``, so there is exactly one
place where a record is turned into a payload and pushed.

The target is ``to_site`` in Data Migration in KGGK, with ``api_key``/``api_secret``.
There is no second "testing" target: whether a site is test or production is decided by
what those fields point at, and by the master switch, which is off until somebody turns
it on.

This replaces the older ``doc_events/item.py`` push, which ran on ``before_validate`` with
blocking HTTP calls and could abort a local save when KGGK was unreachable. Those
functions are still in that file but are no longer hooked.

Everything lives in this single file on purpose so the whole feature can be read, reviewed
and reverted in one place.
"""

import copy
import os
import time
from contextlib import contextmanager
from urllib.parse import quote

import frappe
import requests
from frappe import _
from frappe.utils import (
    add_to_date,
    cint,
    flt,
    get_datetime,
    now_datetime,
    time_diff_in_seconds,
)

# ============================================================================
# SETTINGS, GUARDS AND URL HANDLING
# ============================================================================

SETTINGS = "Data Migration in KGGK"

# Reasons a push is refused. Surfaced verbatim wherever the skip is reported.
SKIP_DISABLED = "'Enable KGGK Sync' is off in Data Migration in KGGK"
SKIP_NO_TARGET = "To Site is not set in Data Migration in KGGK"
SKIP_NO_CREDS = "API Key / API Secret are not set in Data Migration in KGGK"
SKIP_SAME_SITE = "To Site is this site ({0}) - refusing to sync a site to itself"
SKIP_INSECURE = (
    "To Site ({0}) is not https. The API secret is sent on every request, so plain HTTP is "
    "refused; use https, or localhost for a development bench."
)
# The target this run was bound to is not the target configured now. Someone repointed To
# Site while the run was in flight.
SKIP_RETARGETED = (
    "this run was queued for {0} but To Site is now {1} - refusing to send records to a "
    "target the run was not checked against"
)


def strip_scheme(url):
    """Host+path of a site URL, lowercased, with scheme and trailing slash removed."""
    if not url:
        return ""
    value = str(url).strip().lower()
    for prefix in ("https://", "http://"):
        if value.startswith(prefix):
            value = value[len(prefix) :]
            break
    return value.rstrip("/")


def host_of(url):
    """Bare hostname of a site URL - no scheme, no port, no path.

    Comparison happens on the host alone so that ``https://kggk.frappe.cloud/`` and
    ``kggk.frappe.cloud:443`` are recognised as the same site.
    """
    value = strip_scheme(url)
    value = value.split("/")[0]
    return value.split(":")[0]


def base_url(url):
    """Request-ready base URL: scheme preserved (https assumed), no trailing slash."""
    if not url:
        return ""
    value = str(url).strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        value = "https://" + value
    return value


# Hosts allowed to speak plain HTTP. A development bench has no certificate; anything else
# would be putting the API secret on the wire in clear text.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_secure(url):
    """Is this URL safe to put a credential on?"""
    value = str(url or "").strip().lower()
    host = host_of(value)
    if host in LOCAL_HOSTS or host.endswith(".localhost"):
        return True
    return not value.startswith("http://")


def current_site_hosts():
    """Every host string that legitimately identifies the site this code is running on.

    ``get_url()`` follows ``host_name`` in site config, which is not always set on a
    bench; ``frappe.local.site`` is the directory name and is always present. Either
    matching the configured From Site is good enough to treat this as the source site.
    """
    hosts = set()
    try:
        hosts.add(host_of(frappe.utils.get_url()))
    except Exception:
        pass
    site = getattr(frappe.local, "site", None)
    if site:
        hosts.add(host_of(site))
    return {h for h in hosts if h}


def _api_secret():
    """The API secret, whichever way the field is stored.

    ``api_secret`` is a Data field today, so ``get_single_value`` returns it directly. A
    Password field on a Single instead leaves ``*****`` in ``tabSingles`` and keeps the real
    value in ``__Auth`` - and that placeholder authenticates as nothing, producing a 401 that
    looks exactly like a mistyped key and gets debugged in the wrong place. So a value that is
    nothing but asterisks is re-read from ``__Auth``, and converting the field later becomes a
    one-line change to the doctype and nothing else.
    """
    value = frappe.db.get_single_value(SETTINGS, "api_secret")
    if value and set(str(value)) != {"*"}:
        return value

    from frappe.utils.password import get_decrypted_password

    try:
        return get_decrypted_password(
            SETTINGS, SETTINGS, "api_secret", raise_exception=False
        )
    except Exception:
        return None


def is_sync_enabled():
    """The master switch. An absent or unticked field is OFF, deliberately."""
    return bool(cint(frappe.db.get_single_value(SETTINGS, "enable_sync")))


def get_sync_config():
    """Resolve the push configuration, or return ``None`` with the reason it was refused.

    Returns ``(config, reason)``. ``config`` carries ``to_site`` plus ready-to-use
    ``headers``. ``reason`` is ``None`` on success and a human-readable sentence otherwise.
    Callers report the reason; they never guess at it.
    """
    settings = (
        frappe.db.get_value(
            SETTINGS,
            SETTINGS,
            ["from_site", "to_site", "enable_sync", "api_key"],
            as_dict=True,
        )
        or frappe._dict()
    )

    if not cint(settings.get("enable_sync")):
        return None, SKIP_DISABLED

    target = settings.get("to_site")
    if not target:
        return None, SKIP_NO_TARGET

    api_key = settings.get("api_key")
    api_secret = _api_secret()
    if not api_key or not api_secret:
        return None, SKIP_NO_CREDS

    target_host = host_of(target)

    # --- the same-site guards ------------------------------------------------------
    # Never legitimate, never bypassable. A Single doctype travels with a database restore,
    # so a clone of this site arrives already configured to push; without this it pushes
    # straight back into itself, and the inbound write re-fires the hooks on the way in.
    if target_host in current_site_hosts():
        return None, SKIP_SAME_SITE.format(target_host)

    from_site = settings.get("from_site")
    if from_site and host_of(from_site) == target_host:
        return None, SKIP_SAME_SITE.format(target_host)

    if not is_secure(target):
        return None, SKIP_INSECURE.format(target_host)

    return (
        frappe._dict(
            from_site=base_url(from_site),
            to_site=base_url(target),
            # What this configuration *is*, so a job queued against it can tell that the
            # settings changed underneath it. The secret is included because rotating the
            # key is also a change worth noticing; it is hashed, never carried in the clear.
            fingerprint=config_fingerprint(from_site, target, api_key, api_secret),
            headers={
                "Authorization": f"token {api_key}:{api_secret}",
                "Accept": "application/json",
            },
        ),
        None,
    )


def config_fingerprint(from_site, to_site, api_key, api_secret):
    """A short, stable digest of the settings a run was queued against.

    Job arguments are readable by anyone who can open the queue, so this is a hash rather
    than the values themselves.
    """
    import hashlib

    raw = "|".join(
        [
            host_of(from_site),
            host_of(to_site),
            str(api_key or ""),
            str(api_secret or ""),
        ]
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def target_site():
    """The configured target host, whether or not the sync is switched on.

    Sync State rows are keyed by target, so they must still be readable - to be counted, or
    cleared - while the switch is off.
    """
    return host_of(frappe.db.get_single_value(SETTINGS, "to_site"))


def setting(fieldname, default=None):
    value = frappe.db.get_single_value(SETTINGS, fieldname)
    return default if value is None else value


def in_reentrant_context():
    """True when a push must not run because we are inside one, or inside a bulk operation.

    The inbound leg of a sync is an ordinary document save on the receiving site. Without
    this, a site that is both a source and a target ping-pongs writes between the two.
    """
    flags = frappe.flags
    if getattr(flags, "in_kggk_sync", False):
        return True
    # Deliberately not `in_test`: the config guard already refuses on a site with no
    # To Site or credentials, so tests are safe without it, and including it would make
    # the push itself impossible to exercise under `bench run-tests`.
    for flag in (
        "in_migrate",
        "in_install",
        "in_patch",
        "in_import",
        "in_setup_wizard",
    ):
        if getattr(flags, flag, False):
            return True
    return False


# ============================================================================
# HTTP ACCESS TO THE TARGET SITE
# ============================================================================

DEFAULT_TIMEOUT = 30
UPLOAD_TIMEOUT = 120
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 2

# Statuses worth trying again. A 5xx is the target having a bad moment; a 429 is it asking us
# to slow down, which is the one 4xx that is not "your payload is wrong". frappe.cloud rate
# limits, and treating its 429 as fatal drops the record for a reason that would have cleared
# itself in a few seconds.
TOO_MANY_REQUESTS = 429
# A target that asks us to wait longer than this is having a bigger problem than one record.
MAX_RETRY_AFTER = 30


class Response:
    """Uniform result. ``ok`` means the target accepted it; ``error`` is display-ready."""

    def __init__(
        self, status_code=None, data=None, text="", url="", error=None, headers=None
    ):
        self.status_code = status_code
        self.data = data or {}
        self.text = text or ""
        self.url = url
        self.error = error
        self.headers = headers or {}

    @property
    def exc_type(self):
        """The Frappe exception class the target raised, when it named one.

        Far more reliable than matching on the message, which is translated.
        """
        return (self.data or {}).get("exc_type") or ""

    @property
    def ok(self):
        return (
            self.error is None
            and self.status_code is not None
            and self.status_code < 400
        )

    @property
    def not_found(self):
        return self.status_code == 404

    def message(self):
        """The most useful line the target gave us, for the migration log."""
        if self.error:
            return self.error
        exc = self.data.get("exception") or self.data.get("_server_messages") or ""
        if exc:
            return f"HTTP {self.status_code}: {str(exc)[:600]}"
        return f"HTTP {self.status_code}: {self.text[:600]}"


def segment(value):
    """Escape one URL path segment. Item codes legitimately contain '/' and spaces."""
    return quote(str(value), safe="")


def _url(config, path):
    return f"{config.to_site}/{path.lstrip('/')}"


def api_request(
    config,
    method,
    path,
    json=None,
    params=None,
    files=None,
    data=None,
    timeout=None,
    attempts=None,
    retry_connection=True,
):
    """Call the target site, retrying only what is worth retrying.

    A connection error or a 5xx is transient and retried. A 4xx is the target telling us
    the payload is wrong; retrying that just sends the same wrong payload again.

    ``attempts=1`` opts out of the retries entirely. Three attempts on a 30 s timeout with
    2 s and 4 s of backoff is up to 96 seconds for one call - fine inside a background job,
    far too long for anything that has to answer a web request.

    ``retry_connection=False`` is for a call that creates something. A connection error says
    the *answer* was lost, not that the request was: the record may well have been created,
    and sending it again is how one BOM becomes two. Those callers re-ask what happened
    instead of guessing.
    """
    url = _url(config, path)
    timeout = timeout or (UPLOAD_TIMEOUT if files else DEFAULT_TIMEOUT)
    max_attempts = max(int(attempts or MAX_ATTEMPTS), 1)
    headers = dict(config.headers)
    if json is not None:
        headers["Content-Type"] = "application/json"

    last = None
    for attempt in range(1, max_attempts + 1):
        try:
            raw = requests.request(
                method,
                url,
                headers=headers,
                json=json,
                params=params,
                files=files,
                data=data,
                timeout=timeout,
            )
        except requests.exceptions.RequestException as exc:
            last = Response(url=url, error=f"connection failed: {exc}")
            if attempt < max_attempts and retry_connection:
                time.sleep(BACKOFF_SECONDS * attempt)
                continue
            return last

        payload = {}
        try:
            payload = raw.json() or {}
        except ValueError:
            payload = {}

        response = Response(
            status_code=raw.status_code,
            data=payload,
            text=raw.text,
            url=url,
            headers=dict(raw.headers or {}),
        )

        retryable = raw.status_code >= 500 or raw.status_code == TOO_MANY_REQUESTS
        if retryable and attempt < max_attempts:
            last = response
            time.sleep(_retry_delay(response, attempt))
            continue

        return response

    return last or Response(url=url, error="no attempt was made")


def _retry_delay(response, attempt):
    """How long to wait before trying again.

    A 429 usually carries ``Retry-After``; obeying it is both politer and faster than our own
    backoff guess. Anything absurd is clamped - we are retrying one record, not waiting out
    an outage.
    """
    after = (response.headers or {}).get("Retry-After")
    if after:
        try:
            return max(1, min(int(float(after)), MAX_RETRY_AFTER))
        except (TypeError, ValueError):
            pass
    return BACKOFF_SECONDS * attempt


def api_get(config, path, **kwargs):
    return api_request(config, "GET", path, **kwargs)


def api_put(config, path, **kwargs):
    return api_request(config, "PUT", path, **kwargs)


def api_post(config, path, **kwargs):
    return api_request(config, "POST", path, **kwargs)


def api_exists(config, doctype, name):
    """Does this record exist on the target? ``None`` when the check itself failed."""
    if not name:
        return False
    response = api_get(
        config,
        f"/api/resource/{segment(doctype)}/{segment(name)}",
        params={"fields": '["name"]'},
    )
    if response.ok:
        return True
    if response.not_found:
        return False
    return None


# One GET can ask about many names at once. The ceiling is the URL, not the API: gunicorn
# refuses a request line over 4094 bytes, and jewellery item codes are long, so a chunk is
# closed on whichever comes first - the count or the encoded length.
EXISTS_BATCH = 50
MAX_FILTER_CHARS = 3000


def _name_chunks(names):
    """Split names into batches small enough to survive as a query string."""
    chunk, size = [], 0
    for name in names:
        # +6 covers the quotes, comma and percent-encoding overhead of one more entry.
        cost = len(quote(str(name), safe="")) + 6
        if chunk and (len(chunk) >= EXISTS_BATCH or size + cost > MAX_FILTER_CHARS):
            yield chunk
            chunk, size = [], 0
        chunk.append(name)
        size += cost
    if chunk:
        yield chunk


def api_exists_many(config, doctype, names, run=None):
    """Which of these records exist on the target? Returns ``{name: True/False}``.

    The single-record ``api_exists`` costs one round trip per name. Checking the items and
    BOMs of a real Manufacturing Plan that way is ~980 sequential requests, which is minutes
    of wall clock and the reason the prefill button used to time out. This asks in batches of
    fifty instead.

    A name is **absent from the returned mapping** when its batch could not be asked at all -
    the same distinction ``api_exists`` draws by returning ``None``. Callers must not read a
    missing key as "not there".
    """
    found = {}
    names = [n for n in dict.fromkeys(names or []) if n]
    if not names:
        return found

    for chunk in _name_chunks(names):
        response = api_get(
            config,
            f"/api/resource/{segment(doctype)}",
            params={
                "filters": frappe.as_json([["name", "in", chunk]]),
                "fields": frappe.as_json(["name"]),
                # Without this the REST layer quietly caps the answer at 20 rows, and a
                # chunk of fifty would report thirty records as missing that are not.
                "limit_page_length": 0,
            },
        )
        if not response.ok:
            if run:
                run.mismatch(
                    doctype,
                    None,
                    f"could not check whether {len(chunk)} {doctype}(s) exist on target - "
                    f"{response.message()}",
                    kind="LINK-UNKNOWN",
                    once_key=f"existsmany::{doctype}",
                )
            continue

        present = {row.get("name") for row in (response.data.get("data") or [])}
        for name in chunk:
            found[name] = name in present

    return found


def api_identity_many(config, doctype, names, run=None):
    """Which of our records the target holds, found by where they came from.

    Returns ``{our name: the target's name}`` for every record the target says came from us.
    Like `api_exists_many`, a name whose batch could not be asked is **absent** from the
    answer, and so is a name that was asked about and not found - callers tell the two apart
    with the third return value, the set of names that were actually asked.
    """
    found, asked = {}, set()
    names = [n for n in dict.fromkeys(names or []) if n]
    if not names:
        return found, asked

    site = source_host()
    for chunk in _name_chunks(names):
        response = api_get(
            config,
            f"/api/resource/{segment(doctype)}",
            params={
                "filters": frappe.as_json(
                    [
                        [IDENTITY_SOURCE_SITE, "=", site],
                        [IDENTITY_SOURCE_DOCTYPE, "=", doctype],
                        [IDENTITY_SOURCE_NAME, "in", chunk],
                    ]
                ),
                "fields": frappe.as_json(["name", IDENTITY_SOURCE_NAME]),
                "limit_page_length": 0,
                "order_by": "creation asc",
            },
        )
        if not response.ok:
            if run:
                run.mismatch(
                    doctype,
                    None,
                    f"could not ask the target which of {len(chunk)} {doctype}(s) came from this "
                    f"site - {response.message()}",
                    kind="IDENTITY-LOOKUP-FAILED",
                    once_key=f"identitymany::{doctype}",
                )
            continue
        asked.update(chunk)
        for row in response.data.get("data") or []:
            source = row.get(IDENTITY_SOURCE_NAME)
            # Oldest first, and the first one wins - the same choice `lookup_by_identity` makes.
            if source and source not in found:
                found[source] = row.get("name")
    return found, asked


# A preflight is allowed one short attempt and no retries. Its whole job is to answer
# quickly, including - especially - when the answer is bad.
PREFLIGHT_TIMEOUT = 8


def check_connectivity(config):
    """Can we reach the target and are the credentials good? Returns ``(ok, message)``.

    Three outcomes look identical from inside a failed sync and are completely different to
    act on: the host is wrong, the key is wrong, or everything is fine. Asking once, cheaply,
    up front turns a two-minute gateway timeout into an immediate sentence.
    """
    response = api_get(
        config,
        "/api/method/frappe.auth.get_logged_user",
        timeout=PREFLIGHT_TIMEOUT,
        attempts=1,
    )

    if response.error:
        return False, _("{0} could not be reached: {1}").format(
            config.to_site, response.error
        )

    if response.status_code in (401, 403):
        return False, _(
            "{0} rejected the API Key / API Secret. Check the credentials in Data Migration in KGGK."
        ).format(config.to_site)

    if not response.ok:
        return False, _("{0} answered with {1}").format(
            config.to_site, response.message()
        )

    user = response.data.get("message") or "?"
    return True, _("Connected to {0} as {1}").format(config.to_site, user)


# ============================================================================
# RUN STATE AND THE REPORT WRITTEN ON THE TARGET
# ============================================================================

STATUS_QUEUED = "Queued"
STATUS_RUNNING = "Running"
STATUS_COMPLETED = "Completed"
STATUS_PARTIAL = "Partially Completed"
STATUS_FAILED = "Failed"

LOG_DOCTYPE = "KGGK Sync Log"
LOG_ROW_DOCTYPE = "KGGK Sync Log Record"
STATE_DOCTYPE = "KGGK Sync State"

# A run of several hundred records must not produce a document nobody can open. Past this
# the counters keep counting and the rows stop; the summary says so.
MAX_LOG_ROWS = 2000

# Dropped links waiting to be re-applied travel in the enqueue kwargs between chunks, so the
# list has to stay small enough to be a job argument rather than a payload.
MAX_DEFERRED = 500

# Whether a run keeps a KGGK Sync Log, and when it opens one.
#
# ON_PROBLEM exists for the single-record pushes. On a busy site every Item save queues one,
# and an eagerly-created log per save would be a document per save forever, nearly all of
# them empty. Those get a log only if something goes wrong; when they succeed, the Sync
# State row is the record that they happened.
LOG_ALWAYS = "always"
LOG_ON_PROBLEM = "on-problem"
LOG_NEVER = "never"

# One POST carries the whole chunk's problems. Bounded so a run that fails wholesale cannot
# push a multi-megabyte document at a site that is already unhappy.
MAX_REPORT_LINES = 200
MAX_LINE_CHARS = 500
MAX_REPORT_CHARS = 60_000

# Diagnostics, not payload - it gets a shorter leash than a data push.
REPORT_TIMEOUT = 20


def _stamp():
    return now_datetime().strftime("%Y-%m-%d %H:%M:%S")


def _insert_log_row(log_name, idx, row):
    """Append one record row to a log without loading the log."""
    child = frappe.get_doc(
        {
            "doctype": LOG_ROW_DOCTYPE,
            "parent": log_name,
            "parenttype": LOG_DOCTYPE,
            "parentfield": "records",
            "idx": idx,
            **row,
        }
    )
    # The schema still decides what a row may say - the insert skips `validate`, not this.
    child._validate_selects()
    child.db_insert()


def _log_row_count(log_name):
    return frappe.db.count(
        LOG_ROW_DOCTYPE, {"parent": log_name, "parenttype": LOG_DOCTYPE}
    )


def log_skip(reason, doctype=None, name=None):
    """Record a refused push.

    Local only, and deliberately so: a skip means there is no reachable target, so there is
    nowhere to write it but here.
    """
    frappe.logger("kggk_sync").info(
        f"{_stamp()} | SKIP     | {doctype or '-'} | {name or '-'} | {reason}"
    )


# Every way a push can start. Kept in step with the Trigger Select on KGGK Sync Log - an
# unknown value would make the log unsaveable, so `_open_log` falls back to "Manual".
TRIGGERS = (
    "Manual",
    "Manufacturing Plan",
    "Item Update",
    "BOM Update",
    "Prefill",
    "Reconcile",
    "Retry",
    "Revise Field",
)


# The two doctypes this engine pushes, and therefore the only ones whose name on the target
# it can know. Anything else is assumed to be called the same on both sites.
MAPPED_DOCTYPES = ("Item", "BOM")


def _edited_since(doctype, name, sent_version):
    """Has this record been saved after the version that was just pushed?"""
    if not sent_version or doctype not in MAPPED_DOCTYPES:
        return False
    try:
        current = frappe.db.get_value(doctype, name, "modified")
        return bool(current) and get_datetime(current) > get_datetime(sent_version)
    except Exception:
        return False


def mark_state(
    doctype, name, status, target, error=None, local_modified=None, target_name=None
):
    """Record what this site knows about one record on one target.

    This is the memory that makes "transfer later changes" and the hourly reconciler
    possible: without a row saying when a record last went across successfully, there is
    nothing to compare ``tabItem.modified`` against, and every run would either re-push
    everything or nothing.

    Never raises - a bookkeeping failure must not fail the push it is describing.
    """
    if not name or not target:
        return

    def write():
        existing = frappe.db.get_value(
            STATE_DOCTYPE,
            {"record_doctype": doctype, "record_name": name, "target_site": target},
            "name",
        )
        doc = (
            frappe.get_doc(STATE_DOCTYPE, existing)
            if existing
            else frappe.get_doc(
                {
                    "doctype": STATE_DOCTYPE,
                    "record_doctype": doctype,
                    "record_name": name,
                    "target_site": target,
                }
            )
        )

        doc.status = status
        doc.last_error = str(error or "")[:500]
        if target_name:
            doc.target_name = target_name
        if status == "Synced":
            doc.synced_on = now_datetime()
            # The source document's own timestamp, not "now": the reconciler asks whether the
            # record changed *after* the version we sent, and only this answers that.
            doc.local_modified = local_modified or frappe.db.get_value(
                doctype, name, "modified"
            )
            doc.attempts = 0
            if _edited_since(doctype, name, local_modified):
                # Saved again while this push was running. That save's own enqueue was refused
                # (same job id, still running) and its Pending row is what this write replaces, so
                # marking Synced would erase the only memory that a newer version is owed.
                # `local_modified` stays the version that did go across; Pending is picked up by
                # `_redispatch_pending` whether or not hourly reconciliation is on.
                doc.status = "Pending"
        elif status in ("Failed", "Partial"):
            # Partial counts too, or a link that will never resolve is retried by the
            # reconciler every hour until the end of time.
            doc.attempts = cint(doc.attempts) + 1
            if status == "Partial" and local_modified:
                # The version this incomplete transfer attempted. `last_error` says what of it
                # did not arrive; the reconciler retries it while the status stays Partial.
                doc.local_modified = local_modified

        doc.flags.ignore_version = True
        doc.save(ignore_permissions=True)

    # Read-then-write is not atomic, and a plan job, an item save and a prefill can all reach
    # the same record at once. The unique constraint on (type, record, target) is what stops
    # two rows existing; this turns the resulting error into the update it should have been.
    try:
        frappe.db.savepoint("kggk_state")
        write()
    except frappe.exceptions.DuplicateEntryError:
        frappe.db.rollback(save_point="kggk_state")
        try:
            write()
        except Exception:
            frappe.logger("kggk_sync").exception(
                f"could not record sync state for {doctype} {name} after a concurrent insert"
            )
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not record sync state for {doctype} {name}"
        )


def set_state_status(doctype, name, target, status):
    """Change only the status of a Sync State row.

    Deliberately not `mark_state`: that one stamps ``local_modified`` from the record as it
    is *now* whenever the status is Synced. Promoting a record out of Partial after its link
    was repaired would therefore adopt any edit made since the push, and the reconciler would
    never send it. The version stamp belongs to the push that set it.
    """
    if not name or not target:
        return
    try:
        row = frappe.db.get_value(
            STATE_DOCTYPE,
            {"record_doctype": doctype, "record_name": name, "target_site": target},
            "name",
        )
        if row:
            frappe.db.set_value(
                STATE_DOCTYPE, row, "status", status, update_modified=False
            )
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not set sync status for {doctype} {name}"
        )


def target_names(doctype, names, target):
    """``{our name: its name on the target}`` for records we have pushed before.

    The name a record has on the target is not always the name we know it by. ERPNext names a
    BOM ``BOM-{item}-{index}``, and the index counts how many BOMs *that* site already holds
    for the item - so a BOM that is ``-002`` here can quite normally land as ``-001`` there.
    An item here carries Template, Quotation, Sales Order and Manufacturing Process BOMs while
    KGGK receives only the Template one, so the two numberings almost never agree.

    Addressing a record by our name after that point 404s, pushes it again, and leaves another
    duplicate behind on every run. Names we have never recorded map to themselves, which is
    the right guess for a first push.
    """
    names = [n for n in dict.fromkeys(names or []) if n]
    mapping = {n: n for n in names}
    if not names or not target or doctype not in MAPPED_DOCTYPES:
        return mapping

    try:
        for row in frappe.get_all(
            STATE_DOCTYPE,
            filters={
                "record_doctype": doctype,
                "record_name": ("in", names),
                "target_site": target,
            },
            fields=["record_name", "target_name"],
        ):
            if row.target_name:
                mapping[row.record_name] = row.target_name
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not read target names for {doctype}"
        )

    return mapping


def recorded_target_names(doctype, names, target):
    """``{our name: its name on the target}`` for the records we *recorded* - no guesses.

    `target_names` fills the gaps with our own name, which is the right first guess for a push
    and the wrong one for "is it already there?": a same-named record on the target may be
    somebody else's.
    """
    names = [n for n in dict.fromkeys(names or []) if n]
    if not names or not target or doctype not in MAPPED_DOCTYPES:
        return {}
    try:
        return {
            row.record_name: row.target_name
            for row in frappe.get_all(
                STATE_DOCTYPE,
                filters={
                    "record_doctype": doctype,
                    "record_name": ("in", names),
                    "target_site": target,
                    "target_name": ("is", "set"),
                },
                fields=["record_name", "target_name"],
            )
        }
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not read recorded target names for {doctype}"
        )
        return {}


def target_name_for(doctype, name, target):
    """What one record is called on the target, falling back to our own name.

    The fallback is a *guess*, and it is only ever safe where the value is checked before
    use - resolving a Link, where `api_exists` decides. Never use it to address a record we
    are about to overwrite: see `target_name_if_known`.
    """
    return target_names(doctype, [name], target).get(name, name)


def target_name_if_known(doctype, name, target):
    """What the target calls this record, or ``None`` if we have never recorded it.

    The distinction `target_name_for` cannot make, and the one that matters before a write.
    Assuming an unrecorded BOM is called the same thing over there is how a PUT lands on a
    completely unrelated BOM: names are `BOM-{item}-{nnn}`, the index counts that site's own
    BOMs for the item, and KGGK creates BOMs of its own. `BOM-RING-001` exists on both sites
    and means two different things.
    """
    if not name or not target or doctype not in MAPPED_DOCTYPES:
        return None
    try:
        return (
            frappe.db.get_value(
                STATE_DOCTYPE,
                {"record_doctype": doctype, "record_name": name, "target_site": target},
                "target_name",
            )
            or None
        )
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not read the target name for {doctype} {name}"
        )
        return None


def is_synced(doctype, name, target):
    """Has this record ever gone across to this target successfully?"""
    if not name or not target:
        return False
    return bool(
        frappe.db.exists(
            STATE_DOCTYPE,
            {
                "record_doctype": doctype,
                "record_name": name,
                "target_site": target,
                "status": "Synced",
            },
        )
    )


def is_on_target(doctype, name, target):
    """Does the target hold this record at all - complete or not?

    A Partial record is on the target just as much as a Synced one; it is only waiting for a
    link. Deciding "has KGGK got this?" on Synced alone would treat it as new, and the
    "Send Later Changes" switch would not apply to it.
    """
    if not name or not target:
        return False
    return bool(
        frappe.db.exists(
            STATE_DOCTYPE,
            {
                "record_doctype": doctype,
                "record_name": name,
                "target_site": target,
                "status": ("in", ["Synced", "Partial"]),
            },
        )
    )


class SyncRun:
    """One chunk of one run: counters, a problem list, and the report they turn into."""

    def __init__(
        self,
        trigger="Manual",
        reference=None,
        config=None,
        counters=None,
        chunk_index=0,
        log_name=None,
        deferred=None,
        log=LOG_ALWAYS,
        copy_boms=None,
        generation=None,
    ):
        self.trigger = trigger

        # The log's generation this worker was started for. If the supervisor hands the run to
        # another worker it bumps the log's; this one then finds it changed and stops writing.
        self.generation = cint(generation) if generation is not None else None
        self.fenced = False
        self.reference = reference or ""
        self.config = config
        self.chunk_index = chunk_index

        # The KGGK Sync Log this run writes to. Like the counters, the *name* rides in the
        # enqueue kwargs, so every continuation chunk appends to the same document instead of
        # leaving one orphaned log per fifty records.
        self.log_mode = log
        self.log_name = log_name or (self._open_log() if log == LOG_ALWAYS else None)
        self.rows = []

        # Cumulative across chunks. These ride in the enqueue kwargs, not in the database.
        counters = counters or {}
        self.items_synced = int(counters.get("items_synced") or 0)
        self.items_failed = int(counters.get("items_failed") or 0)
        self.boms_synced = int(counters.get("boms_synced") or 0)
        self.boms_failed = int(counters.get("boms_failed") or 0)
        self.mismatches = int(counters.get("mismatches") or 0)
        # Rows past the display cap, across every chunk of the run, so the summary can say so.
        self.rows_dropped = int(counters.get("rows_dropped") or 0)
        # How many rows the log already holds. Asked once per chunk, then counted here; see
        # `_rows_on_log`.
        self._rows_written = None

        self.items_total = 0
        self.boms_total = 0

        # Problems from *this* chunk only. Carrying them forward would grow the queued job
        # payload with every continuation.
        self.problems = []

        # How much of `problems` the log document already has. A chunk flushes several times -
        # after the items, every ten records, and again at the end - and each flush used to
        # append the whole list, so the earliest problems were written once per flush. The
        # counts said "1 failed" while the text listed the failure twice, which reads exactly
        # like a record having been pushed twice. `problems` itself is never cleared: `report`
        # needs the whole list to build the target's Error Log.
        self._problems_written = 0
        self.last_error = ""
        self._once = set()

        # "Does this master exist on the target" answers, reused across the chunk so fifty
        # items do not ask about the same Item Group fifty times.
        self.link_cache = {}

        # The target's copy of a template, by its name there, as `align_template_attributes` last
        # read or wrote it - so the variants of one template do not each read it again.
        self.template_cache = {}

        # `item_code -> Copy BOM`, warmed for the whole chunk by `sync_records`. See
        # `copy_bom_map`.
        self.copy_bom = {}

        # `item_code -> Copy BOM` from the Manufacturing Plan that started this run. Carried in
        # the job kwargs to every chunk, because a plan's push must use the BOM that plan
        # ordered - not whatever a later plan, or a draft, says for the same item.
        self.copy_bom_overrides = dict(copy_boms or {})

        # BOMs being pushed right now, outermost first. A child row that needs a BOM already on
        # this stack is a cycle, and is reported instead of followed.
        self.bom_stack = set()

        # BOMs an Item in this run points at through a target-only field. They are pushed in
        # this run too, or the link has nothing to resolve to. Ordered, de-duplicated.
        self.extra_boms = {}

        # Links dropped because the record they point at was not on the target *yet*. These
        # ride between chunks, because the BOM an Item wants is very often pushed later than
        # the Item itself. See `_apply_deferred_links`.
        self.deferred = [tuple(d) for d in (deferred or [])][:MAX_DEFERRED]

        # Records that reached the target with a link still missing. They are on the target
        # and they are not finished, and calling that "Synced" is what used to lose the link
        # for good: the reconciler compares timestamps, the record looks current, and nothing
        # ever goes back for it. Held as Partial instead, which the reconciler does pick up.
        self.incomplete = set()

        # Why each of those is unfinished, for its Sync State and its log row.
        self.unfinished_reasons = {}

    # -- counters carried to the next chunk ------------------------------------------

    def counters(self):
        return {
            "items_synced": self.items_synced,
            "items_failed": self.items_failed,
            "boms_synced": self.boms_synced,
            "boms_failed": self.boms_failed,
            "mismatches": self.mismatches,
            "rows_dropped": self.rows_dropped,
        }

    @property
    def done(self):
        return (
            self.items_synced + self.items_failed + self.boms_synced + self.boms_failed
        )

    # -- the local log ----------------------------------------------------------------
    #
    # Nothing in this block may raise. A run's job is to push records; failing to write its
    # own diary is not a reason to lose the push, so every entry point is wrapped and the
    # failure goes to the logger.

    def _open_log(self):
        """Create the KGGK Sync Log for this run and return its name."""
        if self.log_mode == LOG_NEVER:
            return None
        try:
            doc = frappe.get_doc(
                {
                    "doctype": LOG_DOCTYPE,
                    "trigger": self.trigger if self.trigger in TRIGGERS else "Manual",
                    "reference": str(self.reference or "")[:140],
                    "target_site": (self.config or {}).get("to_site") or "",
                    "status": STATUS_RUNNING,
                    "started_on": now_datetime(),
                }
            )
            doc.insert(ignore_permissions=True)
            return doc.name
        except Exception:
            frappe.logger("kggk_sync").exception("could not open a KGGK Sync Log")
            return None

    def _ensure_log(self):
        """Open the log now, for a run that was only going to log if it went wrong."""
        if self.log_name or self.log_mode != LOG_ON_PROBLEM:
            return
        self.log_mode = LOG_ALWAYS
        self.log_name = self._open_log()

    def row(self, doctype, name, status, message="", action=""):
        """Buffer one record's outcome. Written to the log once per chunk, not per record."""
        if status in ("Failed", "Skipped"):
            self._ensure_log()
        # Against everything the run has written, not this chunk's buffer: every flush emptied
        # the buffer and every chunk started a new one, so the old check never fired.
        if self._rows_on_log() + len(self.rows) >= MAX_LOG_ROWS:
            self.rows_dropped += 1
            return
        self.rows.append(
            {
                "record_doctype": doctype,
                "record_name": str(name)[:140],
                "status": status,
                "action": action[:140],
                "message": str(message or "")[:MAX_LINE_CHARS],
                "synced_on": now_datetime(),
            }
        )

    def heartbeat(self):
        """Say this worker is alive. Redis, not the database: it must not touch the transaction
        a record is being pushed inside, and it is called far more often than a flush."""
        if not self.log_name:
            return
        try:
            frappe.cache().set_value(
                f"kggk_hb::{self.log_name}", time.time(), expires_in_sec=6 * 3600
            )
        except Exception:
            pass

    def _superseded(self):
        """Has this run been handed to another worker since this one started?"""
        if self.generation is None or not self.log_name:
            return False
        try:
            current = cint(
                frappe.db.get_value(LOG_DOCTYPE, self.log_name, "generation")
            )
        except Exception:
            return False
        if current != self.generation:
            self.fenced = True
        return self.fenced

    def _rows_on_log(self):
        """How many record rows the log already has. One indexed count per chunk."""
        if self._rows_written is None:
            self._rows_written = 0
            if self.log_name and self.log_mode != LOG_NEVER:
                try:
                    self._rows_written = _log_row_count(self.log_name)
                except Exception:
                    frappe.logger("kggk_sync").exception(
                        f"could not count rows on {self.log_name}"
                    )
        return self._rows_written

    def flush(self, status=None):
        """Append this chunk's rows and update counters, progress and status on the log.

        Appends, never rewrites. Loading the whole log and saving it back on every flush made
        each flush cost the size of the log so far - quadratic over a large run - and the form
        polling it downloaded the lot every few seconds. New rows are inserted on their own and
        the parent's fields change in one statement.

        Rows leave the buffer only once their insert has committed; a flush that fails is rolled
        back to its savepoint and leaves them to be written next time.
        """
        if not self.log_name or self.log_mode == LOG_NEVER:
            return
        try:
            if not frappe.db.exists(LOG_DOCTYPE, self.log_name):
                # Somebody deleted it mid-run. Stop trying rather than raising every chunk.
                self.log_name = None
                return
        except Exception:
            frappe.logger("kggk_sync").exception(f"could not load {self.log_name}")
            return
        if self._superseded():
            # Another worker owns this run now. Writing would overwrite its account of it.
            return

        self.heartbeat()
        written = self._rows_on_log()
        try:
            frappe.db.savepoint("kggk_flush")

            pending = list(self.rows)
            inserted = 0
            for row in pending:
                try:
                    _insert_log_row(self.log_name, written + inserted + 1, row)
                    inserted += 1
                except frappe.ValidationError:
                    # A row the schema refuses is reported and skipped, not allowed to stop
                    # every later flush from writing anything at all.
                    frappe.logger("kggk_sync").exception(f"log row refused: {row}")
                    self.rows_dropped += 1

            values = dict(self.counters())
            values.pop("rows_dropped", None)
            values["items_total"] = self.items_total
            values["boms_total"] = self.boms_total
            total = self.items_total + self.boms_total
            values["progress"] = (
                min(100.0, (self.done / total) * 100) if total else 100.0
            )
            values["heartbeat_on"] = now_datetime()

            if status:
                values["status"] = status
                values["summary"] = self.summary(status)
                if status == STATUS_RUNNING:
                    # The log was created Queued by whoever asked for the run; this is the
                    # moment a worker actually picked it up.
                    if not frappe.db.get_value(
                        LOG_DOCTYPE, self.log_name, "started_on"
                    ):
                        values["started_on"] = now_datetime()
                else:
                    values["ended_on"] = now_datetime()
                    values["progress"] = 100.0

            unwritten = self.problems[self._problems_written :]
            if unwritten:
                existing = (
                    frappe.db.get_value(LOG_DOCTYPE, self.log_name, "problems") or ""
                )
                values["problems"] = (existing + "\n" + "\n".join(unwritten))[
                    -MAX_REPORT_CHARS:
                ]

            if status and self.rows_dropped:
                values["summary"] += (
                    f" | {self.rows_dropped} more record(s) not listed - the run passed the "
                    f"{MAX_LOG_ROWS}-row display limit"
                )

            frappe.db.set_value(LOG_DOCTYPE, self.log_name, values)
            frappe.db.commit()
            # Only now, so a flush that raised leaves them to be written again next time.
            self._rows_written = written + inserted
            self._problems_written = len(self.problems)
            self.rows = self.rows[len(pending) :]
        except Exception:
            try:
                frappe.db.rollback(save_point="kggk_flush")
            except Exception:
                pass
            frappe.logger("kggk_sync").exception(f"could not update {self.log_name}")

    # -- logging ---------------------------------------------------------------------

    def line(self, level, doctype, name, message):
        frappe.logger("kggk_sync").info(
            f"{_stamp()} | {level:<14} | {doctype or '-'} | {name or '-'} | {message}"
        )

    def problem(self, kind, doctype, name, message, once_key=None):
        """One line for the target's Error Log.

        ``once_key`` collapses a problem that would otherwise repeat per record - a target
        schema we could not read is one fact, not five hundred.
        """
        if once_key is not None:
            if once_key in self._once:
                return
            self._once.add(once_key)
        self.problems.append(
            f"{kind:<14} | {doctype or '-'} | {name or '-'} | {message}"[
                :MAX_LINE_CHARS
            ]
        )
        self.line(kind, doctype, name, message)

    def mismatch(self, doctype, name, message, kind="FIELD-MISSING", once_key=None):
        """Something could not be written to the target. This is the report's whole point."""
        self.mismatches += 1
        self._ensure_log()
        self.problem(kind, doctype, name, message, once_key=once_key)

    def unfinished(self, doctype, name, reason):
        """The record reached the target, and ``reason`` did not. Holds it at Partial.

        Only a missing link used to do this. A failed attachment, a change a submitted record
        refused, a field the target did not have yet - each was logged and the record still
        stamped Synced at the new version, so the reconciler saw nothing to do and the gap was
        permanent.
        """
        key = (doctype, name)
        self.incomplete.add(key)
        reasons = self.unfinished_reasons.setdefault(key, [])
        if reason not in reasons:
            reasons.append(reason)

    def defer_link(self, doctype, name, fieldname, value, link_doctype):
        """Remember a link that was dropped only because its target had not arrived yet.

        ``Item.master_bom`` is the case this exists for: items are pushed before BOMs, so the
        BOM an item points at is never on the target at the moment the item is sent, the link
        is dropped, and until now nothing ever put it back - the item landed on KGGK with no
        BOM attached. Rather than special-casing that one field, every dropped link is
        remembered and retried once its target exists.
        """
        if len(self.deferred) >= MAX_DEFERRED:
            # Past the ceiling the link is not merely deferred, it is dropped - so the record
            # must not be allowed to look finished either.
            self.unfinished(
                doctype, name, f"{fieldname}: {link_doctype} '{value}' not linked"
            )
            return
        self.deferred.append((doctype, name, fieldname, value, link_doctype))
        self.unfinished(
            doctype, name, f"{fieldname}: waiting for {link_doctype} '{value}'"
        )

    # -- outcomes --------------------------------------------------------------------

    def _target_host(self):
        return host_of((self.config or {}).get("to_site"))

    def item_ok(self, name, note="", local_modified=None, target_name=None):
        self.items_synced += 1
        status = "Partial" if ("Item", name) in self.incomplete else "Synced"
        owed = "; ".join(self.unfinished_reasons.get(("Item", name)) or [])
        self.line("OK", "Item", name, note or "synced")
        self.row(
            "Item",
            name,
            status,
            f"{note or 'synced'} | still owed: {owed}" if owed else (note or "synced"),
            action=note,
        )
        mark_state(
            "Item",
            name,
            status,
            self._target_host(),
            error=owed if status == "Partial" else None,
            local_modified=local_modified,
            target_name=target_name,
        )

    def item_failed(self, name, message):
        self.items_failed += 1
        self.last_error = f"Item {name}: {message}"[:1000]
        self.problem("FAILED", "Item", name, message)
        self.row("Item", name, "Failed", message)
        mark_state("Item", name, "Failed", self._target_host(), error=message)

    def bom_ok(self, name, note="", local_modified=None, target_name=None):
        self.boms_synced += 1
        status = "Partial" if ("BOM", name) in self.incomplete else "Synced"
        owed = "; ".join(self.unfinished_reasons.get(("BOM", name)) or [])
        self.line("OK", "BOM", name, note or "synced")
        self.row(
            "BOM",
            name,
            status,
            f"{note or 'synced'} | still owed: {owed}" if owed else (note or "synced"),
            action=note,
        )
        mark_state(
            "BOM",
            name,
            status,
            self._target_host(),
            error=owed if status == "Partial" else None,
            local_modified=local_modified,
            target_name=target_name,
        )

    def bom_failed(self, name, message):
        self.boms_failed += 1
        self.last_error = f"BOM {name}: {message}"[:1000]
        self.problem("FAILED", "BOM", name, message)
        self.row("BOM", name, "Failed", message)
        mark_state("BOM", name, "Failed", self._target_host(), error=message)

    # -- the report ------------------------------------------------------------------

    def summary(self, status):
        return (
            f"{status} | items {self.items_synced}/{self.items_total} synced, "
            f"{self.items_failed} failed | BOMs {self.boms_synced}/{self.boms_total} synced, "
            f"{self.boms_failed} failed | {self.mismatches} field/link problem(s)"
        )

    def finish(self, status=None):
        if status is None:
            if self.items_failed or self.boms_failed:
                status = (
                    STATUS_PARTIAL
                    if (self.items_synced or self.boms_synced)
                    else STATUS_FAILED
                )
            elif self.incomplete or self.mismatches:
                # Everything was accepted, and something is still not right over there - a
                # link never resolved, a field could not be written. "Completed" would put
                # that behind a green tick and nobody would look again.
                status = STATUS_PARTIAL
            else:
                status = STATUS_COMPLETED
        self.line("INFO", None, None, f"=== sync finished: {self.summary(status)} ===")
        self.flush(status)
        self.report(status)
        return status

    def report(self, status=STATUS_RUNNING):
        """Write this chunk's problems as one Error Log on the target site.

        One document per chunk, not one per record. A real plan carries several hundred
        items; per-record reporting would mean as many POSTs, each with its own retries and
        timeout, at the exact moment the target is least able to answer - the reporter would
        time the job out before the sync did. It would also bury the answer in hundreds of
        rows instead of stating it once.

        Nothing here may raise. This runs at the tail of a background job whose entire
        purpose is not to disturb the Manufacturing Plan that started it.
        """
        if not self.problems:
            return False

        title = f"KGGK sync: {self.trigger} {self.reference}".strip()
        if self.chunk_index:
            title = f"{title} (chunk {self.chunk_index + 1})"

        body_lines = [
            self.summary(status),
            f"source: {(self.config or {}).get('from_site') or frappe.local.site}",
            f"at: {_stamp()}",
            "",
            *self.problems[:MAX_REPORT_LINES],
        ]
        if len(self.problems) > MAX_REPORT_LINES:
            body_lines.append(f"... and {len(self.problems) - MAX_REPORT_LINES} more")
        body = "\n".join(body_lines)[:MAX_REPORT_CHARS]

        try:
            if not self.config:
                raise ValueError("no target configuration")

            # reference_doctype is deliberately left unset: it is a Link to DocType, and if
            # the target has no "Manufacturing Plan" the POST fails validation and the whole
            # report is lost over a decoration.
            response = api_post(
                self.config,
                "/api/resource/Error Log",
                json={"method": title[:140], "error": body},
                timeout=REPORT_TIMEOUT,
                # Creates an Error Log row: a resend after a lost answer makes a second one.
                attempts=1,
            )
            if response.ok:
                return True
            reason = response.message()
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"

        # Last resort only. The target is this report's home; writing locally is here so a
        # report is never silently lost, and it says on its face that it is a fallback.
        try:
            frappe.logger("kggk_sync").error(
                f"could not write Error Log to target: {reason}"
            )
            frappe.log_error(
                f"FALLBACK - the sync report could not be written to the testing site "
                f"({reason}), so it is here instead.\n\n{body}",
                title[:140],
            )
        except Exception:
            pass
        return False


# ============================================================================
# ATTACHMENTS
# ============================================================================

# A CAD or video attachment can be large. Beyond this we log and move on rather than
# holding a worker open on a 200 MB multipart POST.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


# How long the "this local file is already that file on the target" answer is trusted.
FILE_MAP_TTL = 24 * 60 * 60


def _file_map_key(config):
    return f"kggk_file_map::{host_of(config.to_site)}"


def _remember_upload(config, file_url, target_url):
    """Note that a public file has already been uploaded, for the rest of the day.

    This used to live on ``frappe.local``, which lasts one request - and a run is a chain of
    background jobs, one per chunk. A catalogue image shared by 490 items was therefore
    re-uploaded once per chunk, twenty times over a full run. Redis outlives the chunk.
    """
    try:
        frappe.cache().hset(_file_map_key(config), file_url, target_url)
        frappe.cache().expire(_file_map_key(config), FILE_MAP_TTL)
    except Exception:
        pass


def _recall_upload(config, file_url):
    try:
        return frappe.cache().hget(_file_map_key(config), file_url)
    except Exception:
        return None


def _find_file_doc(file_url):
    """The File record behind a field value, preferring an exact url match."""
    rows = frappe.get_all(
        "File",
        filters={"file_url": file_url},
        fields=["name", "file_name", "is_private"],
        order_by="creation desc",
        limit=1,
    )
    if not rows:
        return None
    return frappe.get_doc("File", rows[0].name)


def upload(config, file_url, target_doctype, target_name, fieldname, run=None):
    """Upload one attachment and return the target's file url, or ``None``.

    Public files are cached for the run so a catalogue image shared by fifty items is
    uploaded once. Private files are uploaded per document, because the target serves them
    only to users with permission on the document they are attached to.
    """

    if not file_url:
        return None

    # Already absolute - the target can fetch it directly, nothing to upload.
    if str(file_url).startswith(("http://", "https://")):
        return file_url

    already = _recall_upload(config, file_url)
    if already:
        return already

    file_doc = _find_file_doc(file_url)
    if not file_doc:
        if run:
            run.mismatch(
                target_doctype,
                target_name,
                f"{fieldname}: no File record for {file_url}, field skipped",
            )
        return None

    try:
        content = file_doc.get_content()
    except Exception as exc:
        if run:
            run.mismatch(
                target_doctype,
                target_name,
                f"{fieldname}: cannot read {file_url} ({exc}), field skipped",
            )
        return None

    if content is None:
        if run:
            run.mismatch(
                target_doctype,
                target_name,
                f"{fieldname}: {file_url} is empty, field skipped",
            )
        return None

    if len(content) > MAX_UPLOAD_BYTES:
        if run:
            run.mismatch(
                target_doctype,
                target_name,
                f"{fieldname}: {file_url} is {len(content) // (1024 * 1024)} MB, over the "
                f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit, field skipped",
            )
        return None

    is_private = cint(file_doc.is_private)
    file_name = file_doc.file_name or os.path.basename(file_url) or "attachment"
    # A large attachment is the slowest thing a run does. Alive, not stuck.
    run and run.heartbeat()

    response = api_post(
        config,
        "/api/method/upload_file",
        data={
            "doctype": target_doctype,
            "docname": target_name,
            "fieldname": fieldname,
            "is_private": is_private,
            "file_name": file_name,
        },
        files={"file": (file_name, content)},
        # Creates a File row on the target: a resend after a lost answer makes a second one. A
        # failed upload is recorded as a mismatch and picked up again by the next push.
        attempts=1,
    )

    if not response.ok:
        if run:
            run.mismatch(
                target_doctype,
                target_name,
                f"{fieldname}: upload of {file_url} failed - {response.message()}",
            )
        return None

    new_url = (response.data.get("message") or {}).get("file_url")
    if not new_url:
        if run:
            run.mismatch(
                target_doctype,
                target_name,
                f"{fieldname}: upload of {file_url} returned no file_url",
            )
        return None

    if not is_private:
        # Private files are deliberately not remembered: the target serves them only to users
        # with permission on the document they hang off, so each document needs its own copy.
        _remember_upload(config, file_url, new_url)
    return new_url


def upload_all(config, attachments, target_doctype, target_name, run=None):
    """Upload every attachment for a document. Returns ``fieldname -> new url``."""
    resolved = {}
    for fieldname, value in (attachments or {}).items():
        new_url = upload(config, value, target_doctype, target_name, fieldname, run=run)
        if new_url:
            resolved[fieldname] = new_url
    return resolved


# ============================================================================
# PAYLOAD BUILT FROM THE DOCTYPE DEFINITION
# ============================================================================

# Pure layout - never has a value worth sending. "Image" belongs here too: those fields are
# read-only mirrors of an Attach field (item_image_preview mirrors image), and the target
# recomputes them.
LAYOUT_TYPES = {
    "Section Break",
    "Column Break",
    "Tab Break",
    "HTML",
    "HTML Editor",
    "Button",
    "Fold",
    "Heading",
    "Image",
}

ATTACH_TYPES = {"Attach", "Attach Image"}
TABLE_TYPES = {"Table", "Table MultiSelect"}
LINK_TYPES = {"Link"}

# Frappe-owned columns. Sending these either does nothing or actively corrupts the target.
ALWAYS_EXCLUDE = {
    "name",
    "owner",
    "creation",
    "modified",
    "modified_by",
    "docstatus",
    "idx",
    "doctype",
    "parent",
    "parentfield",
    "parenttype",
    "amended_from",
    "naming_series",
    "_user_tags",
    "_comments",
    "_assign",
    "_liked_by",
    "_seen",
}

# Per-doctype exclusions, each for a stated reason.
DOCTYPE_EXCLUDE = {
    # The target rebuilds the explosion from `items` on save; sending ours fights it.
    "BOM": {"exploded_items"},
}

CHILD_EXCLUDE = ALWAYS_EXCLUDE - {"idx"}

_TARGET_FIELD_TTL = 600
# A failed lookup is cached briefly so a dead target is not re-asked once per record, but
# not so long that a target coming back up stays invisible for ten minutes.
_TARGET_FIELD_FAIL_TTL = 60


# The Company on the two sites is not the same record. They are separate installations whose
# Company names were typed independently - "Gurukrupa Export Private Limited" here can be
# "Gurukrupa Export" there, or a different legal entity entirely. `company` is *mandatory* on
# a BOM, so a name the target does not have is not a field that gets quietly dropped: it
# blocks the whole record, which is exactly the
#
#     required master(s) missing on target - company: Company '...' does not exist on target
#
# that this exists to answer. Set Target Company in Data Migration in KGGK to the name KGGK
# uses and every Company link is rewritten to it on the way out.
COMPANY_DOCTYPE = "Company"


def target_company():
    """The Company name to write onto records on the target, or ``None`` to send ours.

    Cached for the request: it is asked once per Company link per row, and a jewellery BOM
    has a great many rows.
    """
    cached = getattr(frappe.local, "kggk_target_company", "unset")
    if cached == "unset":
        value = setting("target_company")
        cached = str(value).strip() or None if value else None
        frappe.local.kggk_target_company = cached
    return cached


# Where a doctype keeps its company when it has no field of its own. Item is the case: there
# is no `Item.company`, only `item_defaults` rows, so an Item with no defaults row reaches
# the target carrying no company at all - and then nothing on KGGK knows which company it
# belongs to. Only tables named here get a row created; rewriting a value that is already
# there is safe anywhere, inventing a row is not.
COMPANY_DEFAULT_TABLES = {"Item": "item_defaults"}


def translate_company(fieldtype, options, value):
    """Swap a Company link for the target's Company. Any other field is returned unchanged."""
    if not value or fieldtype not in LINK_TYPES or options != COMPANY_DOCTYPE:
        return value
    return target_company() or value


def target_company_abbr():
    """The Company abbreviation on the target, or ``None`` to send tax template names as they are."""
    cached = getattr(frappe.local, "kggk_target_company_abbr", "unset")
    if cached == "unset":
        value = setting("target_company_abbr")
        cached = str(value).strip() or None if value else None
        frappe.local.kggk_target_company_abbr = cached
    return cached


def translate_tax_template(fieldtype, options, value):
    """Swap the company suffix of an Item Tax Template link for the target's.

    "GST 12% - GEPL" becomes "GST 12% - KGJPL". A name that does not end with its own
    company's suffix is returned unchanged.
    """
    if not value or fieldtype not in LINK_TYPES or options != "Item Tax Template":
        return value
    target_abbr = target_company_abbr()
    if not target_abbr:
        return value
    company = frappe.get_cached_value("Item Tax Template", value, "company")
    source_abbr = company and frappe.get_cached_value("Company", company, "abbr")
    suffix = f" - {source_abbr}" if source_abbr else None
    if not suffix or not value.endswith(suffix) or source_abbr == target_abbr:
        return value
    return value[: -len(suffix)] + f" - {target_abbr}"


# A confirmed company is remembered for the run rather than asked once per record.
_COMPANY_CHECK_TTL = 600


def verify_target_company(config, run=None):
    """Does the configured Target Company exist on the target? Returns ``(ok, message)``.

    Worth one call before a run rather than finding out per record. Target Company is a Data
    field - it has to be, because it names a Company in another database - so a typo saves
    cleanly and then rewrites the company on *every* Item and BOM to something that does not
    exist. Without this the operator gets hundreds of identical failures naming a value they
    are sure they typed correctly.

    A lookup that cannot be completed does not block: refusing to sync because a check timed
    out would be worse than the thing it guards against, and the per-record link check still
    catches it further down.
    """
    company = target_company()
    if not company:
        return True, ""

    key = f"kggk_company_ok::{host_of(config.to_site)}::{company}"
    if frappe.cache().get_value(key, expires=True):
        return True, ""

    found = api_exists(config, COMPANY_DOCTYPE, company)
    if found is None:
        message = _(
            "Could not check whether Company '{0}' exists on {1}; continuing."
        ).format(company, host_of(config.to_site))
        if run:
            run.mismatch(
                None, None, message, kind="COMPANY-UNKNOWN", once_key="targetcompany"
            )
        return True, message

    if not found:
        return False, _(
            "Target Company '{0}' does not exist on {1}. Every Item and BOM would be rewritten "
            "to it and refused. Check the exact name in KGGK's Company list, or clear the "
            "field to send this site's own company."
        ).format(company, host_of(config.to_site))

    frappe.cache().set_value(key, 1, expires_in_sec=_COMPANY_CHECK_TTL)
    return True, ""


def stamp_company(doctype, payload, allowed_fields=None):
    """Put the target's company on the record, whether or not ours carried one.

    `translate_company` only rewrites a value that is already there, which is enough for a
    BOM - `company` is mandatory, so there is always one to rewrite - and not enough for an
    Item, whose company lives only in `item_defaults` and is often not set at all.

    Does nothing when Target Company is blank; then the record goes as it always did.
    """
    company = target_company()
    if not company:
        return

    meta = frappe.get_meta(doctype)

    # A Company link on the record itself (BOM.company).
    for df in meta.fields:
        if df.fieldtype in LINK_TYPES and df.options == COMPANY_DOCTYPE:
            if allowed_fields is None or df.fieldname in allowed_fields:
                payload[df.fieldname] = company

    table = COMPANY_DEFAULT_TABLES.get(doctype)
    if not table:
        return
    if allowed_fields is not None and table not in allowed_fields:
        return

    # The company, and nothing else.
    #
    # Thirteen of Item Default's sixteen fields are links to Warehouse, Account or Cost
    # Center, every one of them scoped to the company of the row it sits in. Carrying those
    # across under a different company's name is how a KGGK Item ends up defaulting to a
    # Gurukrupa warehouse, or is rejected outright because the account does not exist there -
    # and child-row links are not checked by `_strip_missing_links`, so the failure arrives as
    # the whole Item being refused with a message about a field nobody was thinking about.
    #
    # It also settles the several-companies case: one target company means one row, and
    # rewriting each source row to the same name would send duplicates that the target
    # rejects. What KGGK wants for its own defaults is KGGK's business to set.
    payload[table] = [{"company": company, "idx": 1}]


def _numeric_attributes():
    """Item Attributes whose value must be sent as a number, cached per request."""
    if getattr(frappe.local, "kggk_numeric_attributes", None) is None:
        frappe.local.kggk_numeric_attributes = set(
            frappe.get_all(
                "Item Attribute", filters={"numeric_values": 1}, pluck="name"
            )
        )
    return frappe.local.kggk_numeric_attributes


def _child_rows(doc, df, allowed=None):
    """Rows of one child table, restricted to fields the target's child doctype has.

    ``allowed=None`` means we could not learn the target's child schema, so everything is
    sent and the target decides - the same fallback the parent uses.
    """
    rows = []
    for row in doc.get(df.fieldname) or []:
        data = {}
        meta = frappe.get_meta(df.options)
        for child_df in meta.fields:
            if child_df.fieldtype in LAYOUT_TYPES or child_df.fieldtype in TABLE_TYPES:
                continue
            if child_df.fieldname in CHILD_EXCLUDE:
                continue
            if allowed is not None and child_df.fieldname not in allowed:
                continue
            value = row.get(child_df.fieldname)
            if value is None:
                continue
            # Child rows carry Company too - `Item.item_defaults` above all - and one wrong
            # company in a row rejects the whole parent just as surely as the parent's own.
            value = translate_company(child_df.fieldtype, child_df.options, value)
            value = translate_tax_template(child_df.fieldtype, child_df.options, value)
            data[child_df.fieldname] = value
        if row.get("idx") is not None:
            data["idx"] = row.get("idx")
        # Preserve the historical coercion: a numeric Item Attribute must not arrive as text.
        if (
            df.options == "Item Variant Attribute"
            and data.get("attribute") in _numeric_attributes()
        ):
            data["attribute_value"] = flt(data.get("attribute_value"))
        rows.append(data)
    return rows


def _child_gap(doc, df, allowed):
    """Child fieldnames that carry a value here and do not exist on the target."""
    missing = set()
    meta = frappe.get_meta(df.options)
    for row in doc.get(df.fieldname) or []:
        for child_df in meta.fields:
            name = child_df.fieldname
            if not name or name in allowed or name in CHILD_EXCLUDE:
                continue
            if child_df.fieldtype in LAYOUT_TYPES or child_df.fieldtype in TABLE_TYPES:
                continue
            if row.get(name) not in (None, "", 0, []):
                missing.add(name)
    return missing


def _is_custom(doctype, fieldname):
    """Is this a Custom Field here - something Create Missing Fields can put on the target?"""
    try:
        field = frappe.get_meta(doctype).get_field(fieldname)
        return bool(field and cint(field.get("is_custom_field")))
    except Exception:
        return False


def build_payload(doc, allowed_fields=None, run=None, config=None):
    """Return ``(payload, attachments)`` for one document.

    ``attachments`` maps fieldname -> source file url; those are uploaded separately,
    because an Attach field holds a path and the target has no such file.

    Fields the target does not have are dropped and reported on ``run`` here rather than
    handed back for a caller to remember - that report is the point of this run.
    """
    meta = frappe.get_meta(doc.doctype)
    excluded = ALWAYS_EXCLUDE | DOCTYPE_EXCLUDE.get(doc.doctype, set())

    payload = {}
    attachments = {}
    dropped = []

    for df in meta.fields:
        name = df.fieldname
        if not name or df.fieldtype in LAYOUT_TYPES or name in excluded:
            continue

        if allowed_fields is not None and name not in allowed_fields:
            value = doc.get(name)
            # Only worth reporting when we actually had something to send.
            if value not in (None, "", 0, []):
                dropped.append(name)
            continue

        if df.fieldtype in ATTACH_TYPES:
            value = doc.get(name)
            if value:
                attachments[name] = value
            continue

        if df.fieldtype in TABLE_TYPES:
            # A jewellery BOM carries several big child tables. One custom field the target
            # is missing on one of them rejects the whole BOM, with a message that names the
            # child row rather than the field - so compare these too, not just the parent's.
            child_allowed = None
            if config is not None and df.options:
                child_allowed = get_target_fields(config, df.options, run=run)
                if child_allowed is not None:
                    missing = _child_gap(doc, df, child_allowed)
                    custom_missing = [m for m in missing if _is_custom(df.options, m)]
                    if run and custom_missing:
                        run.unfinished(
                            doc.doctype,
                            doc.name,
                            f"{name}: {len(custom_missing)} custom field(s) not on the target yet",
                        )
                    if missing:
                        run and run.mismatch(
                            doc.doctype,
                            doc.name,
                            f"{name}: {len(missing)} field(s) do not exist on the target's "
                            f"{df.options}, dropped: "
                            + ", ".join(sorted(missing)[:15]),
                            kind="FIELD-MISSING",
                            once_key=f"childgap::{df.options}",
                        )
            rows = _child_rows(doc, df, allowed=child_allowed)
            if rows:
                payload[name] = rows
            continue

        value = doc.get(name)
        if value is None:
            continue
        if df.fieldtype in ("Check",):
            value = cint(value)
        value = translate_company(df.fieldtype, df.options, value)
        payload[name] = value

    # Last, so it applies whether or not the source carried a company of its own.
    stamp_company(doc.doctype, payload, allowed_fields)

    # Date, Datetime, Time and Decimal values come off the doc as Python objects that the
    # JSON encoder in `requests` cannot serialise. frappe's encoder can, so round-trip the
    # whole payload through it once rather than special-casing field types here.
    payload = frappe.parse_json(frappe.as_json(payload))

    if run and dropped:
        names = sorted(dropped)
        # A custom field is one the target can be given - Create Missing Fields does it - so the
        # value it carries is owed, and the record is held Partial until it can go across. A
        # standard field the target lacks is a different app version: reported, and not
        # something a retry can ever fix, so it does not hold the record open.
        custom = [n for n in names if _is_custom(doc.doctype, n)]
        if custom:
            run.unfinished(
                doc.doctype,
                doc.name,
                f"{len(custom)} custom field(s) not on the target yet: "
                + ", ".join(custom[:10]),
            )
        run.mismatch(
            doc.doctype,
            doc.name,
            f"{len(names)} field(s) do not exist on the target, dropped: "
            + ", ".join(names[:25])
            + (f" (+{len(names) - 25} more)" if len(names) > 25 else ""),
            kind="FIELD-MISSING",
        )

    return payload, attachments


# Links without which the record is meaningless on the target, beyond those the schema
# already marks mandatory. A BOM whose `item` was dropped is not a lesser BOM, it is a
# broken one - better to fail the record loudly than to create rubbish on the target.
ESSENTIAL_LINKS = {"BOM": {"item"}, "Item": {"item_group", "stock_uom", "variant_of"}}


def link_fields(doctype):
    """``fieldname -> (target doctype, is_essential)`` for every Link field."""
    essential = ESSENTIAL_LINKS.get(doctype, set())
    out = {}
    for df in frappe.get_meta(doctype).fields:
        if df.fieldtype in LINK_TYPES and df.options:
            out[df.fieldname] = (df.options, bool(df.reqd) or df.fieldname in essential)

    # Fields this site does not have. They are in the payload all the same, and a link is a
    # link: without this the target's name for the BOM is never substituted for ours.
    for field in TARGET_ONLY_FIELDS.get(doctype, ()):
        if field["fieldtype"] in LINK_TYPES and field.get("options"):
            out[field["fieldname"]] = (field["options"], False)

    return out


def dynamic_link_fields(doctype):
    """``fieldname -> the fieldname holding its doctype`` for every Dynamic Link field.

    A Dynamic Link does not name its doctype in the schema - it names another field that does -
    so `link_fields` above cannot see it and `LINK_TYPES` deliberately excludes it. That left
    these fields sent verbatim, and `BOM.custom_creation_docname` points at the Manufacturing
    Plan that built the BOM, which is a document the target never receives. Every plan-triggered
    BOM was therefore rejected whole with a LinkValidationError naming "Creation Docname".
    """
    return {
        df.fieldname: df.options
        for df in frappe.get_meta(doctype).fields
        if df.fieldtype == "Dynamic Link" and df.options
    }


def _schema_unknown(run, doctype, message):
    """Say that we could not learn the target's schema, once per doctype per chunk.

    Reported, not raised. Sending everything and letting the target reject what it does not
    want still beats refusing to sync - but it must not be silent, because the whole point
    of this run is to find out what the target is missing, and "we never managed to ask" is
    a different answer from "nothing is missing".
    """
    if run:
        run.mismatch(
            doctype,
            None,
            f"{message}; every field will be sent and the target left to decide, so this run "
            "cannot say which fields are missing",
            kind="SCHEMA-UNKNOWN",
            once_key=f"schema::{doctype}",
        )
    else:
        frappe.logger("kggk_sync").warning(
            f"kggk target schema for {doctype}: {message}"
        )


def get_target_fields(config, doctype, run=None):
    """Fieldnames the target site has for ``doctype``.

    ``None`` means the lookup failed - the caller then sends everything and lets the target
    decide, which is strictly better than refusing to sync. Every route to ``None`` is
    reported, because a silent one is indistinguishable from a clean run.
    """

    # The target host is part of the key. Without it, repointing To Site serves the previous
    # target's field list for the next ten minutes, and every field the new target does have
    # gets dropped as "missing".
    cache_key = f"kggk_target_fields::{host_of(config.to_site)}::{doctype}"
    # `expires=True` is load-bearing, not decoration. On a miss, frappe's `get_value` stores
    # the None it just failed to find in `frappe.local.cache`, while `set_value` with a TTL
    # writes only to redis - so every later read in the same worker hits that cached None and
    # re-fetches. Since `push_item` asks once per record, the schema was being pulled from
    # the target twice for every single record: ~2000 wasted round trips on a 980-record run.
    cached = frappe.cache().get_value(cache_key, expires=True)
    if cached:
        return set(cached)
    if cached is not None:
        # An empty list is the negative sentinel: a recent lookup failed. Still a failure,
        # so still reported - a cached silence is silence.
        _schema_unknown(
            run, doctype, "the target's field list could not be read recently"
        )
        return None

    fields = set(ALWAYS_EXCLUDE)

    response = api_get(config, f"/api/resource/DocType/{segment(doctype)}")
    if not response.ok:
        frappe.cache().set_value(cache_key, [], expires_in_sec=_TARGET_FIELD_FAIL_TTL)
        _schema_unknown(
            run, doctype, f"could not read the target's DocType - {response.message()}"
        )
        return None

    rows = (response.data.get("data") or {}).get("fields") or []
    if not rows:
        # A DocType with no fields is not a real answer. Treating it as one would drop every
        # field on every record and report the target as having nothing at all.
        frappe.cache().set_value(cache_key, [], expires_in_sec=_TARGET_FIELD_FAIL_TTL)
        _schema_unknown(
            run, doctype, "the target returned a DocType definition with no fields"
        )
        return None

    on_submit = set()
    for row in rows:
        if row.get("fieldname"):
            fields.add(row["fieldname"])
            if cint(row.get("allow_on_submit")):
                on_submit.add(row["fieldname"])

    custom = api_get(
        config,
        "/api/resource/Custom Field",
        params={
            "filters": frappe.as_json([["dt", "=", doctype]]),
            "fields": frappe.as_json(["fieldname", "allow_on_submit"]),
            "limit_page_length": 0,
        },
    )
    if not custom.ok:
        # The dangerous branch. Standard fields are known and custom ones are not, so the set
        # looks complete and is not: every custom field on the record would be dropped as
        # "missing on target" and cached that way. A confident wrong answer is worse than no
        # answer, so this counts as a failure rather than a partial success.
        frappe.cache().set_value(cache_key, [], expires_in_sec=_TARGET_FIELD_FAIL_TTL)
        _schema_unknown(
            run,
            doctype,
            f"could not read the target's Custom Fields - {custom.message()}",
        )
        return None

    for row in custom.data.get("data") or []:
        if row.get("fieldname"):
            fields.add(row["fieldname"])
            # A Custom Field carries its own "Allow on Submit". Reading only the DocType's rows
            # left every custom field the target lets change after submit out of the fallback.
            if cint(row.get("allow_on_submit")):
                on_submit.add(row["fieldname"])

    # Property Setters change "Allow on Submit" on standard fields, either way. Without them the
    # answer is a guess, so an unreadable list makes the after-submit rules unknown rather than
    # quietly standard - see `get_target_submit_fields`.
    overrides = _allow_on_submit_overrides(config, doctype)
    if overrides is not None:
        for fieldname, allowed in overrides.items():
            (on_submit.add if allowed else on_submit.discard)(fieldname)

    frappe.cache().set_value(
        cache_key, sorted(fields), expires_in_sec=_TARGET_FIELD_TTL
    )
    frappe.cache().set_value(
        _submit_fields_key(config, doctype),
        {"known": overrides is not None, "fields": sorted(on_submit)},
        expires_in_sec=_TARGET_FIELD_TTL,
    )
    return fields


def _allow_on_submit_overrides(config, doctype):
    """``{fieldname: allowed}`` from the target's Property Setters, or ``None`` if unreadable."""
    response = api_get(
        config,
        "/api/resource/Property Setter",
        params={
            "filters": frappe.as_json(
                [["doc_type", "=", doctype], ["property", "=", "allow_on_submit"]]
            ),
            "fields": frappe.as_json(["field_name", "value"]),
            "limit_page_length": 0,
        },
    )
    if not response.ok:
        return None
    return {
        row.get("field_name"): bool(cint(row.get("value")))
        for row in response.data.get("data") or []
        if row.get("field_name")
    }


def _submit_fields_key(config, doctype):
    return f"kggk_target_submit_fields::{host_of(config.to_site)}::{doctype}"


def get_target_submit_fields(config, doctype, run=None):
    """Fields the target still allows to change after a document is submitted, or ``None``.

    The target's *effective* rules: its DocType, its Custom Fields' own setting and its Property
    Setters. ``None`` means they could not all be read - the fallback must then refuse rather
    than decide on half an answer.

    Populated as a side effect of ``get_target_fields``; this only reads it back, and asks
    for the schema first if nobody has yet.
    """
    cached = frappe.cache().get_value(_submit_fields_key(config, doctype), expires=True)
    if cached is None:
        get_target_fields(config, doctype, run=run)
        cached = frappe.cache().get_value(
            _submit_fields_key(config, doctype), expires=True
        )
    if not isinstance(cached, dict) or not cached.get("known"):
        return None
    return set(cached.get("fields") or [])


def _value_differs(current, wanted):
    """Would sending ``wanted`` change a field whose value on the target is ``current``?

    Tables are compared row by row on the keys we send, ignoring the target's row names: a
    submitted BOM's unchanged recipe is not a change, and reporting it as blocked on every
    update would bury the one that is.
    """
    if isinstance(wanted, list) or isinstance(current, list):
        mine, theirs = wanted or [], current or []
        if len(mine) != len(theirs):
            return True
        for ours, existing in zip(mine, theirs):
            for key, value in (ours or {}).items():
                if key in ("name", "idx") or key in CHILD_EXCLUDE:
                    continue
                if _value_differs((existing or {}).get(key), value):
                    return True
        return False
    if current in (None, "") and wanted in (None, ""):
        return False
    if isinstance(wanted, (int, float)) or isinstance(current, (int, float)):
        try:
            return flt(current) != flt(wanted)
        except Exception:
            pass
    return str(current) != str(wanted)


def _submitted_update(
    config, doctype, target_id, path, update_data, refusal, run=None, editor=None
):
    """Apply what a submitted record on the target still allows, and name the rest.

    ``editor`` goes on the retry only, and only when there is something to retry with: it is
    not a field, so it is no change, and the target does not refuse it.

    Compared against what the target holds now, so only fields that would actually *change*
    count: an unchanged frozen field is not a blocked change. If the target's after-submit rules
    or its current values cannot be read, nothing is sent and the record fails with that reason
    - deciding on a guess is how a permitted change was silently dropped before.

    Returns the same ``(response, action, target_name, blocked)`` as `_send`.
    """
    allowed = get_target_submit_fields(config, doctype, run=run)
    if allowed is None:
        return (
            Response(
                error="the target has submitted this record, and its after-submit rules (Custom "
                "Fields / Property Setters) could not be read, so nothing was changed"
            ),
            "updated",
            target_id,
            [],
        )

    current = api_get(config, path)
    if not current.ok:
        return (
            Response(
                error="the target has submitted this record, and its current values could not "
                f"be read to work out what would change - {current.message()}"
            ),
            "updated",
            target_id,
            [],
        )

    theirs = (current.data or {}).get("data") or {}
    changed = {k: v for k, v in update_data.items() if _value_differs(theirs.get(k), v)}
    if not changed:
        return (
            Response(status_code=200, data={"data": {"name": target_id}}),
            "unchanged (submitted on target)",
            target_id,
            [],
        )

    reduced = {k: v for k, v in changed.items() if k in allowed}
    blocked = sorted(set(changed) - set(reduced))
    if not reduced:
        return refusal, "updated", target_id, blocked
    retry = api_put(config, path, json={**reduced, **(editor or {})})
    action = "updated (submitted on target)" if retry.ok else "updated"
    return retry, action, target_id, blocked


# ============================================================================
# THE PUSH PIPELINE
# ============================================================================

# Fields that identify a record and cannot be changed on an existing one.
#
# `attributes` is a variant's definition, sent when the variant is created and never again.
# Child rows lose their `name` on the way out, so the target rebuilds them as new rows, and
# ERPNext refuses any change to a variant's attribute rows once the item has stock - so an
# ordinary description edit would be rejected on every retry. Changing what a stocked variant
# *is* is a business decision for KGGK, not something a sync does on the side.
IMMUTABLE_ON_UPDATE = {
    "Item": {"variant_of", "item_code", "attributes"},
    "BOM": {"item"},
}

# Fields the target owns once the record exists there. Sent to seed a new record, never to
# overwrite an existing one.
#
# `item_defaults` holds KGGK's own warehouse, expense account and cost centre per company.
# Rewriting it on every update replaced KGGK's configured row with a bare company row - the
# REST update replaces a child table wholesale - so their defaults were wiped by an
# unrelated description edit here.
TARGET_OWNED_ON_UPDATE = {"Item": {"item_defaults"}}


def _update_exclusions(doctype):
    """Everything an update must leave alone on the target."""
    return IMMUTABLE_ON_UPDATE.get(doctype, set()) | TARGET_OWNED_ON_UPDATE.get(
        doctype, set()
    )


def explicit_clears(doc, allowed_fields=None):
    """Fields that are empty here and must be emptied on the target too. Updates only.

    The REST update only touches the keys it is given, so a value removed here - a cleared
    link, the last row of a child table, a removed image - used to stay on the target for ever
    while the record was stamped Synced. Every field this site owns is sent explicitly empty
    instead: ``None`` for a scalar, ``[]`` for a table, ``""`` for an attachment, whose File is
    left alone - only the reference is removed.

    Never cleared: fields the target owns (`TARGET_OWNED_ON_UPDATE`, the identity stamp, the
    target-only fields), fields an update may not change, and fields the target does not have.
    """
    meta = frappe.get_meta(doc.doctype)
    skip = (
        ALWAYS_EXCLUDE
        | DOCTYPE_EXCLUDE.get(doc.doctype, set())
        | _update_exclusions(doc.doctype)
        | {f["fieldname"] for f in IDENTITY_FIELDS}
        | {f["fieldname"] for f in TARGET_ONLY_FIELDS.get(doc.doctype, ())}
    )
    clears = {}
    for df in meta.fields:
        name = df.fieldname
        if not name or df.fieldtype in LAYOUT_TYPES or name in skip:
            continue
        if allowed_fields is not None and name not in allowed_fields:
            continue
        value = doc.get(name)
        if df.fieldtype in TABLE_TYPES:
            if not value:
                clears[name] = []
        elif df.fieldtype in ATTACH_TYPES:
            if not value:
                clears[name] = ""
        elif value is None:
            clears[name] = None
    return clears


def _merge_company_defaults(config, doctype, target_id, update_data, run=None):
    """Give an existing target record a row for the Target Company, if it has none.

    A deliberate merge: every row KGGK already has goes back unchanged, with its own `name`,
    and the one missing company row is added. If the target's rows cannot be read, nothing is
    sent - preserving KGGK's defaults beats guessing at them.
    """
    table = COMPANY_DEFAULT_TABLES.get(doctype)
    company = target_company()
    if not table or not company:
        return

    response = api_get(config, f"/api/resource/{segment(doctype)}/{segment(target_id)}")
    if not response.ok:
        run and run.line(
            "INFO",
            doctype,
            target_id,
            f"{table}: could not read the target's rows, left unchanged",
        )
        return

    rows = ((response.data or {}).get("data") or {}).get(table) or []
    if any(row.get("company") == company for row in rows):
        return

    keep = [
        {
            key: value
            for key, value in row.items()
            if key in ("name", "idx") or key not in CHILD_EXCLUDE
        }
        for row in rows
    ]
    keep.append({"company": company})
    update_data[table] = keep


# ---------------------------------------------------------------------------------
# RECORD IDENTITY ON THE TARGET
# ---------------------------------------------------------------------------------
#
# A record's *name* is not its identity across two sites. ERPNext names a BOM
# `BOM-{item}-{nnn}` where the index counts how many BOMs that site already holds for the
# item, so the same design is `-002` here and `-001` there, and `BOM-RING-001` exists on
# both sites meaning different things. Addressing a record by name alone therefore either
# overwrites something unrelated or creates a duplicate.
#
# So every record we push carries where it came from, and that triple - source site, source
# doctype, source name - is what we look it up by. It is stable across renames on either
# side, it survives our Sync State table being lost, and it makes the push an upsert rather
# than a guess.

IDENTITY_SOURCE_SITE = "custom_kggk_source_site"
IDENTITY_SOURCE_DOCTYPE = "custom_kggk_source_doctype"
IDENTITY_SOURCE_NAME = "custom_kggk_source_name"

# Created on the target for each doctype we push. `read_only` because they are bookkeeping,
# not data anybody there should edit; `no_copy` so an amended document does not inherit an
# identity belonging to another record.
IDENTITY_FIELDS = (
    {
        "fieldname": IDENTITY_SOURCE_SITE,
        "label": "Source Site",
        "fieldtype": "Data",
        "read_only": 1,
        "no_copy": 1,
        "description": "Set by the Gurukrupa sync. The site this record was pushed from.",
    },
    {
        "fieldname": IDENTITY_SOURCE_DOCTYPE,
        "label": "Source DocType",
        "fieldtype": "Data",
        "read_only": 1,
        "no_copy": 1,
        "description": "Set by the Gurukrupa sync.",
    },
    {
        "fieldname": IDENTITY_SOURCE_NAME,
        "label": "Source Name",
        "fieldtype": "Data",
        "read_only": 1,
        "no_copy": 1,
        # The lookup runs on this for every record in a run; without the index it is a full
        # table scan of the target's Item table each time.
        "search_index": 1,
        "description": "Set by the Gurukrupa sync. The name this record has on the source site.",
    },
)


# ---------------------------------------------------------------------------------
# FIELDS THAT EXIST ONLY ON THE TARGET
# ---------------------------------------------------------------------------------
#
# KGGK needs to know which BOM a design was ordered from, and this site has nowhere to put
# that on the Item. The answer lives on the Manufacturing Plan row that ordered it, so
# mirroring it onto `tabItem` here would add a column that nothing on this site reads or
# maintains.
#
# So the field exists on KGGK only: created there by Check / Prefill Target Site, and given
# its value at push time from this site's documents. Exactly the arrangement the three
# identity fields above use, for the same reason - there is nothing here to mirror.
#
# A Link field listed here is picked up by `link_fields`, so it gets the same treatment as
# `Item.master_bom`: translated to the target's name for the BOM, dropped if that BOM is not
# there yet, and re-applied by the relink pass once it arrives.

# The source's `modified` for the version a target record holds. The receiver refuses an older
# push once this exists, so a late retry cannot put a record back in time.
SOURCE_VERSION_FIELD = {
    "fieldname": "custom_kggk_source_version",
    "label": "Source Version",
    "fieldtype": "Datetime",
    "read_only": 1,
    "no_copy": 1,
    "description": "Set by the Gurukrupa sync. The version of the source record this holds.",
}

TARGET_ONLY_FIELDS = {
    "BOM": (SOURCE_VERSION_FIELD,),
    "Item": (
        SOURCE_VERSION_FIELD,
        {
            "fieldname": "custom_copy_bom",
            "label": "Copy BOM",
            "fieldtype": "Link",
            "options": "BOM",
            "insert_after": "master_bom",
            "read_only": 1,
            # Next to Master BOM in the Item list on KGGK, which is where it gets read.
            "in_list_view": 1,
            "description": (
                "Set by the Gurukrupa sync. The Copy BOM of the Manufacturing Plan that sent "
                "this item, otherwise of its latest submitted subcontracting plan row. Not the "
                "item's master BOM."
            ),
        },
    ),
}


# Where the value comes from: the Manufacturing Plan row that ordered the item. The plan is
# also what triggers the push, so by the time a chunk runs the row is there and submitted.
#
# The Purchase Order the plan raises carries the same value on `custom_copy_bom`, but reading
# it there would be a longer way round to the same answer, and that field is a Custom Field
# that not every site has.
COPY_BOM_SOURCE = ("Manufacturing Plan Table", "copy_bom")


def _copy_bom_source_ready():
    """Can this site be asked for a Copy BOM at all?

    Asking for a column - or a table - that is not there is a SQL error, and this runs inside
    a push: the savepoint would turn it into "unexpected error" against every item in the
    chunk.
    """
    doctype, fieldname = COPY_BOM_SOURCE
    try:
        return bool(frappe.db.has_column(doctype, fieldname))
    except Exception:
        # No such table - the app that owns Manufacturing Plan is not installed here.
        return False


def copy_bom_map(item_codes):
    """``item_code -> the Copy BOM of its latest submitted subcontracting plan row`` (or ``None``).

    The rule when no plan is driving the run - an Item or BOM save, the hourly check, a retry.
    A run started by a plan uses that plan's own rows instead; see `copy_bom_for`.

    Only rows that can actually have ordered something count: submitted, and subcontracting -
    the rows that send work to KGGK. A draft or an internal row used to win simply by being
    newer. Ties on creation are broken by plan name and row index, so the same data always
    gives the same answer.

    Every requested code is a key, so a miss is cached as firmly as a hit.
    """
    found = {code: None for code in item_codes}
    if not item_codes or not _copy_bom_source_ready():
        return found

    doctype, source_field = COPY_BOM_SOURCE
    rows = frappe.get_all(
        doctype,
        filters={
            "item_code": ("in", list(item_codes)),
            source_field: ("is", "set"),
            "parenttype": "Manufacturing Plan",
            "docstatus": 1,
            "subcontracting": 1,
        },
        fields=[
            "item_code",
            f"{source_field} as copy_bom",
            "creation",
            "parent",
            "idx",
        ],
        order_by="creation asc, parent asc, idx asc",
    )

    # Oldest first, so the newest row for an item is the one left standing: the field says what
    # was last ordered, not what was ordered first.
    for row in rows:
        found[row.item_code] = row.copy_bom

    return found


def copy_bom_for(run, item_code):
    """One item's Copy BOM: the triggering plan's choice, else the latest submitted row's.

    `sync_records` warms the cache for a whole chunk in one pair of queries. This covers what
    that missed - a variant's template, or the finished-goods item a BOM pulled in.
    """
    if item_code in run.copy_bom_overrides:
        return run.copy_bom_overrides[item_code]
    if item_code not in run.copy_bom:
        run.copy_bom.update(copy_bom_map([item_code]))
    return run.copy_bom.get(item_code)


def _linked_bom(item_code):
    """Any BOM this item is linked to, for an item no plan row names a Copy BOM for.

    `Item.master_bom` first, because that is the one a person chose. Failing that the item's
    own default BOM, then its newest active one - an item that is linked to a BOM should carry
    that link to KGGK rather than arrive with the field empty.
    """
    master = frappe.db.get_value("Item", item_code, "master_bom")
    if master:
        return master

    for filters in (
        {"item": item_code, "is_default": 1, "docstatus": ("<", 2)},
        {"item": item_code, "is_active": 1, "docstatus": ("<", 2)},
    ):
        found = frappe.get_all(
            "BOM", filters=filters, pluck="name", order_by="creation desc", limit=1
        )
        if found:
            return found[0]
    return None


def target_only_values(run, doctype, name):
    """What to send for the fields that exist only on the target, for one record."""
    if doctype == "Item":
        if not _copy_bom_source_ready():
            # Said once, not per item. Silence here would look exactly like every item simply
            # having no Purchase Order.
            run.mismatch(
                "Item",
                None,
                "{0}.{1} does not exist on this site, so Copy BOM cannot be worked out for "
                "any item".format(*COPY_BOM_SOURCE),
                kind="SOURCE-FIELD-MISSING",
                once_key="copybom::source",
            )
            return {}
        bom = copy_bom_for(run, name) or _linked_bom(name)
        if bom:
            # The BOM goes in this run as well. Choosing it here and leaving it to arrive by
            # chance is how an Item came to point at a BOM that was never sent.
            run.extra_boms.setdefault(bom, None)
            return {"custom_copy_bom": bom}
    return {}


def source_host():
    """The host this site is known by, for stamping onto records we push."""
    try:
        host = host_of(frappe.utils.get_url())
        if host:
            return host
    except Exception:
        pass
    return host_of(getattr(frappe.local, "site", "") or "")


def _identity_values(doctype, name):
    return {
        IDENTITY_SOURCE_SITE: source_host(),
        IDENTITY_SOURCE_DOCTYPE: doctype,
        IDENTITY_SOURCE_NAME: str(name),
    }


def _identity_key(config, doctype):
    return f"kggk_identity_ready::{host_of(config.to_site)}::{doctype}"


def ensure_identity_fields(config, doctype, run=None):
    """Make sure the target can hold - and be searched by - a record's origin.

    Returns True when the target has all three fields. Without them the upsert has nothing
    to look a record up by and has to fall back to matching on name, which is the behaviour
    this exists to replace, so a failure here is reported rather than passed over.
    """
    cached = frappe.cache().get_value(_identity_key(config, doctype), expires=True)
    if cached:
        return True

    existing = get_target_fields(config, doctype, run=run)
    if existing is None:
        # We could not read the schema at all. Nothing is safe to conclude.
        return False

    missing = [f for f in IDENTITY_FIELDS if f["fieldname"] not in existing]
    for field in missing:
        row = dict(field)
        row["dt"] = doctype
        ok, message = _create_custom_field(config, row)
        if not ok:
            run and run.mismatch(
                doctype,
                None,
                f"could not create {row['fieldname']} on the target - {message}. Records will "
                "be matched by name instead, which cannot tell two sites' BOMs apart.",
                kind="IDENTITY-UNAVAILABLE",
                once_key=f"identity::{doctype}",
            )
            return False

    if missing:
        # The schema just changed; whatever we cached about it is a field list short.
        frappe.cache().delete_value(
            f"kggk_target_fields::{host_of(config.to_site)}::{doctype}"
        )

    frappe.cache().set_value(
        _identity_key(config, doctype), 1, expires_in_sec=_TARGET_FIELD_TTL
    )
    return True


def lookup_by_identity(config, doctype, name, run=None):
    """What the target calls the record that came from our ``name``, or ``None``.

    ``None`` means "not there" only when the question was actually answered; a lookup that
    failed returns ``_LOOKUP_FAILED`` so the caller refuses to create rather than creating a
    duplicate on the strength of a timeout.
    """
    identity = _identity_values(doctype, name)
    response = api_get(
        config,
        f"/api/resource/{segment(doctype)}",
        params={
            "filters": frappe.as_json(
                [
                    [IDENTITY_SOURCE_SITE, "=", identity[IDENTITY_SOURCE_SITE]],
                    [IDENTITY_SOURCE_DOCTYPE, "=", doctype],
                    [IDENTITY_SOURCE_NAME, "=", str(name)],
                ]
            ),
            "fields": frappe.as_json(["name"]),
            "limit_page_length": 0,
            "order_by": "creation asc",
        },
    )
    if not response.ok:
        run and run.mismatch(
            doctype,
            name,
            f"could not ask the target which record came from this one - {response.message()}",
            kind="IDENTITY-LOOKUP-FAILED",
            once_key=f"idlookup::{doctype}",
        )
        return _LOOKUP_FAILED

    rows = response.data.get("data") or []
    if not rows:
        return None
    if len(rows) > 1:
        # The target already holds duplicates of this record. Say so - it is a data problem
        # over there that no amount of syncing will fix - and keep using the oldest, so that
        # every later run addresses the same one instead of alternating between them.
        run and run.mismatch(
            doctype,
            name,
            f"the target holds {len(rows)} records that all claim to come from this one "
            f"({', '.join(r.get('name') for r in rows[:5])}); using the oldest",
            kind="TARGET-DUPLICATE",
        )
    return rows[0].get("name")


# Distinct from None, which means "asked, and it is not there".
_LOOKUP_FAILED = object()


# Doctypes whose name means a different thing on each site, so our name is never a safe guess
# for theirs. ERPNext numbers a BOM `BOM-{item}-{nnn}` by counting that site's own BOMs for the
# item, so `BOM-RING-001` exists on both sites and is two different BOMs. An Item is named
# `field:item_code`, which does mean the same thing on both, so it is deliberately not here.
NAME_DIVERGES = {"BOM"}


def remote_link_name(
    config, link_doctype, value, target_host, run=None, cache=None, probe=False
):
    """The target's name for a linked record, or ``None`` when it cannot be known.

    `target_name_for` falls back to our own name, and its docstring calls that safe "where the
    value is checked before use". For a BOM it is not: `api_exists` only says that *something*
    of that name is over there, not that it is this record. That is how an Item's Copy BOM came
    to point at the target's own BOM of the same number - a different BOM entirely.

    So for those doctypes the mapping has to be real: what we recorded when we pushed it, or -
    with ``probe`` - what the target says when asked by identity.

    ``probe`` is off in the main pass on purpose. An unmapped BOM is usually one this very run
    is about to push, and asking the target about each one would be an extra round trip per
    item for an answer that is about to change. The link is dropped and deferred instead, and
    the relink pass asks once, at the end, for whatever is still unresolved.
    """
    if link_doctype not in NAME_DIVERGES:
        return target_name_for(link_doctype, value, target_host)

    known = target_name_if_known(link_doctype, value, target_host)
    if known or not probe:
        return known

    # Never pushed from here, or the Sync State row was lost. Ask before giving up: an earlier
    # run may well have pushed it.
    key = ("identity", link_doctype, value)
    if cache is not None and key in cache:
        return cache[key]

    found = lookup_by_identity(config, link_doctype, value, run=run)
    resolved = None if found is _LOOKUP_FAILED else found
    if cache is not None:
        cache[key] = resolved
    return resolved


def _link_exists(config, doctype, value, cache):
    key = (doctype, value)
    if key not in cache:
        cache[key] = api_exists(config, doctype, value)
    return cache[key]


def _translate_child_links(config, doc, data, run, push_dependency=None):
    """Give every Item and BOM link inside a child row the name the target uses.

    `_strip_missing_links` only looks at the parent's own fields, and `_child_rows` only rewrote
    Company - so a BOM row's `bom_no` (a sub-assembly) went across under our name. Where the
    target numbered that sub-assembly differently it pointed at nothing, and the parent was
    refused; where the target happened to have a BOM of that number it pointed at a different
    recipe and was accepted.

    A BOM link with no known target record is pushed first through ``push_dependency`` and then
    resolved. One that still cannot be resolved blocks the parent with the row named: dropping a
    component from a recipe to make it save is not an option.

    Returns a list of blocking problems; empty means every child link resolved.
    """
    blocking = []
    target_host = host_of(config.to_site)
    for df in frappe.get_meta(doc.doctype).fields:
        if df.fieldtype not in TABLE_TYPES or not df.options:
            continue
        rows = data.get(df.fieldname)
        if not rows:
            continue
        links = {
            child.fieldname: child.options
            for child in frappe.get_meta(df.options).fields
            if child.fieldtype in LINK_TYPES and child.options in MAPPED_DOCTYPES
        }
        for row in rows:
            for fieldname, link_doctype in links.items():
                value = row.get(fieldname)
                if not value:
                    continue
                remote = remote_link_name(
                    config,
                    link_doctype,
                    value,
                    target_host,
                    run,
                    run.link_cache,
                    probe=True,
                )
                if (
                    remote is None
                    and push_dependency
                    and push_dependency(link_doctype, value)
                ):
                    remote = remote_link_name(
                        config,
                        link_doctype,
                        value,
                        target_host,
                        run,
                        run.link_cache,
                        probe=True,
                    )
                if remote is None:
                    blocking.append(
                        f"{df.fieldname} row {row.get('idx') or '?'}: {fieldname} {link_doctype} "
                        f"'{value}' is not on the target and could not be sent first"
                    )
                    continue
                if remote != value:
                    row[fieldname] = remote
    return blocking


def _strip_missing_links(config, doc, data, run, cache):
    """Drop optional Link values the target does not have; refuse on essential ones.

    Dropping an optional link - one Item Category, one Sizer Type - keeps the record
    syncing instead of failing whole on a single absent master. Dropping a mandatory one
    would create a broken record on the target, so that blocks the push instead.

    Returns a list of blocking problems; empty means it is safe to send.
    """
    blocking = []
    target_host = host_of(config.to_site)
    for fieldname, (link_doctype, essential) in link_fields(doc.doctype).items():
        value = data.get(fieldname)
        if not value:
            continue

        # A link to an Item or a BOM has to carry the name the *target* uses, which is not
        # always ours. Sending our name would point the link at nothing, or worse at the
        # wrong record.
        remote_value = remote_link_name(
            config, link_doctype, value, target_host, run, cache
        )
        if remote_value is None:
            # Nothing over there is known to be this record. Treated exactly as missing:
            # dropped and deferred, so it is re-applied once the record is pushed.
            found = False
        else:
            if remote_value != value:
                data[fieldname] = remote_value
            found = _link_exists(config, link_doctype, remote_value, cache)

        if found is None:
            # The check itself failed - a timeout, a 500, a 403. Treating that as "it is
            # there" sends the value anyway and the target rejects the whole record with a
            # message that blames something else entirely.
            run.mismatch(
                doc.doctype,
                doc.name,
                f"{fieldname}: could not check whether {link_doctype} '{remote_value}' exists "
                "on target, sending it anyway",
                kind="LINK-UNKNOWN",
                once_key=f"linkcheck::{link_doctype}",
            )
            continue
        if found:
            continue
        if essential:
            blocking.append(
                f"{fieldname}: {link_doctype} '{remote_value or value}' is not on the target"
            )
            continue
        data.pop(fieldname, None)
        # Deferred with OUR name. The target may not have named it yet - that happens when
        # it is pushed, later in this same run - so the translation has to wait until the
        # relink pass rather than being frozen in now.
        run.defer_link(doc.doctype, doc.name, fieldname, value, link_doctype)
        run.mismatch(
            doc.doctype,
            doc.name,
            f"{fieldname}: {link_doctype} '{remote_value or value}' is not on the target, "
            "field dropped for now - will be re-applied if it arrives later in this run",
            kind="LINK-MISSING",
        )

    _strip_missing_dynamic_links(config, doc, data, run, cache)
    return blocking


def _strip_missing_dynamic_links(config, doc, data, run, cache):
    """Drop Dynamic Link pairs whose record the target does not have.

    Never blocking, whatever the schema says: a Dynamic Link is provenance on every doctype
    this engine sends - which Quotation, Sales Order or Manufacturing Plan built this BOM - and
    none of those documents is ever copied to the target, so a missing one is expected rather
    than a reason to refuse the record.
    """
    target_host = host_of(config.to_site)
    for fieldname, options_field in dynamic_link_fields(doc.doctype).items():
        value = data.get(fieldname)
        link_doctype = data.get(options_field) or doc.get(options_field)
        # Frappe does not validate a dynamic link whose doctype half is blank, so neither do we.
        if not value or not link_doctype:
            continue

        remote_value = target_name_for(link_doctype, value, target_host)
        if remote_value != value:
            data[fieldname] = remote_value

        # Ask about the doctype before asking about the record. A dynamic link's value differs
        # per record - one Order id per Item - so the per-record check cannot be cached and a
        # plan of five hundred items would pay five hundred round trips to learn the same
        # thing. The doctype answer is cached and settles all of them at once.
        if _link_exists(config, "DocType", link_doctype, cache) is False:
            found = False
        else:
            found = _link_exists(config, link_doctype, remote_value, cache)

        if found is None:
            run.mismatch(
                doc.doctype,
                doc.name,
                f"{fieldname}: could not check whether {link_doctype} '{remote_value}' exists "
                "on target, sending it anyway",
                kind="LINK-UNKNOWN",
                once_key=f"linkcheck::{link_doctype}",
            )
            continue
        if found:
            continue

        # Both halves, together. A docname without its doctype is meaningless, and a doctype
        # left behind pointing at nothing is worse than no provenance at all.
        data.pop(fieldname, None)
        data.pop(options_field, None)

        if link_doctype in PUSHED_DOCTYPES:
            run.defer_link(doc.doctype, doc.name, fieldname, value, link_doctype)
            note = (
                "dropped for now - will be re-applied if it arrives later in this run"
            )
        else:
            # Deferring this would be a promise the engine cannot keep: nothing in a run ever
            # pushes a Manufacturing Plan, so the record would sit at Partial for ever and the
            # hourly reconciler would pick it up again every hour, for ever.
            note = f"dropped - {link_doctype} documents are never copied to the target"

        run.mismatch(
            doc.doctype,
            doc.name,
            f"{fieldname}: {link_doctype} '{remote_value}' does not exist on target, field "
            + note,
            kind="LINK-MISSING",
        )


def _apply_deferred_links(config, run):
    """Put back the links that were dropped only because their target arrived later.

    Items are pushed before BOMs, so ``Item.master_bom`` is always dropped on the way out and
    the item lands on KGGK unlinked. This runs after the BOMs, re-checks the whole backlog in
    batched calls rather than one per link, and PUTs back the ones that now resolve.

    What is still missing keeps the LINK-MISSING line it already has - it is a genuine gap,
    not an ordering artefact.
    """
    if not run.deferred:
        return

    target_host = host_of(config.to_site)

    # The value each deferred link was dropped with - always OUR name for the record it points
    # at. Whatever this pass resolves it to is transport, valid for this attempt only; what goes
    # back into the backlog must be the source key, or the next attempt looks up the target's
    # name as if it were ours and can never resolve it.
    source_value = {(dt, nm, fn): value for dt, nm, fn, value, _ld in run.deferred}

    # Now, not when the link was dropped: the record it points at may have been pushed since,
    # and only now do we know what the target decided to call it.
    remote = {}
    for _dt, _name, _field, value, link_doctype in run.deferred:
        remote.setdefault(link_doctype, set()).add(value)
    remote = {
        link_doctype: {
            value: remote_link_name(
                config,
                link_doctype,
                value,
                target_host,
                run,
                run.link_cache,
                probe=True,
            )
            for value in sorted(values)
        }
        for link_doctype, values in remote.items()
    }

    exists = {}
    for link_doctype, mapping in remote.items():
        exists[link_doctype] = api_exists_many(
            config, link_doctype, sorted({v for v in mapping.values() if v}), run=run
        )

    # One PUT per record, not per field, so an item with two recovered links costs one call.
    updates = {}
    still_missing = []
    for doctype, name, fieldname, value, link_doctype in run.deferred:
        remote_value = remote.get(link_doctype, {}).get(value) or value
        if (
            remote.get(link_doctype, {}).get(value) is None
            and link_doctype in NAME_DIVERGES
        ):
            # Still nothing on the target that is known to be this record. Re-applying our own
            # name here is what pointed an Item's Copy BOM at the target's own BOM.
            still_missing.append((doctype, name, fieldname, link_doctype, value))
        elif exists.get(link_doctype, {}).get(remote_value):
            fields = updates.setdefault((doctype, name), {})
            fields[fieldname] = remote_value
            # A Dynamic Link was dropped as a pair - the docname and the field naming its
            # doctype - so it has to come back as a pair, or the target holds a docname with no
            # doctype to resolve it against.
            type_field = dynamic_link_fields(doctype).get(fieldname)
            if type_field:
                fields[type_field] = link_doctype
        else:
            still_missing.append((doctype, name, fieldname, link_doctype, value))

    # Records that will still be waiting on something after this pass, whatever happens to
    # the PUTs below. Only a record on neither list has actually been completed.
    unfinished = {(doctype, name) for doctype, name, _f, _ld, _v in still_missing}

    for (doctype, name), fields in updates.items():
        # The record being patched may itself be under a different name over there.
        known = target_name_if_known(doctype, name, target_host)
        if not known:
            # The state row is missing - `mark_state` swallows its own failures, so this can
            # happen after a push that otherwise worked. Ask the target directly rather than
            # either guessing our own name, which is what lands a PUT on an unrelated record,
            # or giving up on a link we can still repair.
            found = lookup_by_identity(config, doctype, name, run=run)
            known = None if found is _LOOKUP_FAILED else found

        if not known:
            run.mismatch(
                doctype,
                name,
                f"{', '.join(sorted(fields))}: cannot be re-linked - the target has no record "
                "that came from this one, and its name there was never recorded",
                kind="RELINK-FAILED",
            )
            unfinished.add((doctype, name))
            continue

        run.heartbeat()
        response = api_put(
            config,
            f"/api/resource/{segment(doctype)}/{segment(known)}",
            # The link completes the change somebody made here, so it is theirs on KGGK too.
            json={**fields, **_editor_values(_editor_of_record(doctype, name))},
        )
        if response.ok:
            run.line("RELINKED", doctype, name, ", ".join(sorted(fields)))
        else:
            run.mismatch(
                doctype,
                name,
                f"{', '.join(sorted(fields))}: could not be re-linked on target - "
                f"{response.message()}",
                kind="RELINK-FAILED",
            )
            # A failed relink is not a lost one. Put it back in the backlog so the next chunk,
            # and failing that the hourly reconciler, tries again - under the source name it
            # was dropped with, not the target name this attempt resolved it to.
            for fieldname in fields:
                key = (doctype, name, fieldname)
                if key not in source_value:
                    # The doctype half of a Dynamic Link pair, not a deferred link of its own.
                    continue
                link_doctype = next(
                    (ld for dt, nm, fn, _v, ld in run.deferred if (dt, nm, fn) == key),
                    None,
                )
                still_missing.append(
                    (doctype, name, fieldname, link_doctype, source_value[key])
                )
            unfinished.add((doctype, name))

    # Whatever is finished is finished: promote it out of Partial so the reconciler stops
    # carrying it. Anything still waiting keeps its Partial row and will be picked up again.
    for doctype, name in {k for k in updates} - unfinished:
        run.incomplete.discard((doctype, name))
        set_state_status(doctype, name, target_host, "Synced")

    for doctype, name, fieldname, link_doctype, value in still_missing:
        run.incomplete.add((doctype, name))
        set_state_status(doctype, name, target_host, "Partial")
        run.line(
            "LINK-PENDING",
            doctype,
            name,
            f"{fieldname}: {link_doctype} '{value}' still absent",
        )

    # Only what could not be resolved is worth carrying into the next chunk.
    run.deferred = [
        (doctype, name, fieldname, value, link_doctype)
        for doctype, name, fieldname, link_doctype, value in still_missing
    ]


def _adopt_same_named(config, doctype, name, run=None):
    """The target already holds a record under our own name. Claim it, if nobody else has.

    The sync this replaced pushed by name and stamped no identity, so KGGK holds Items and BOMs
    that `lookup_by_identity` cannot recognise. Every one of them answers "not there", is then
    created, and the create dies on a duplicate primary key - for ever, because nothing in a
    later run can get past it either.

    Adopting on a name is exactly the guess the identity fields exist to prevent, so this adopts
    only what is demonstrably unclaimed: a record whose identity fields are empty, or which
    already says it came from here. One that names a different source is a real collision - two
    sites' records sharing a name - and is reported rather than overwritten.

    Returns the target's name for the record on adoption, otherwise ``None``.
    """
    response = api_get(config, f"/api/resource/{segment(doctype)}/{segment(name)}")

    if response.not_found:
        # Then the duplicate was not on the name at all, but on some other unique index -
        # `Item.item_code` against a differently named record, say. Nothing here to adopt, and
        # the original error is the honest thing to report.
        return None

    if not response.ok:
        run and run.mismatch(
            doctype,
            name,
            "the target refused this record as a duplicate and could not then be asked about "
            f"the record it already has - {response.message()}",
            kind="ADOPT-FAILED",
        )
        return None

    existing = (response.data or {}).get("data") or {}
    ours = _identity_values(doctype, name)
    claimed = {field: existing.get(field) for field in ours}
    target_id = existing.get("name") or name

    if any(claimed.values()) and claimed != ours:
        run and run.mismatch(
            doctype,
            name,
            f"the target already has a {doctype} called '{target_id}', and it came from "
            f"{claimed.get(IDENTITY_SOURCE_SITE) or 'an unnamed site'} "
            f"({claimed.get(IDENTITY_SOURCE_DOCTYPE) or '?'} "
            f"'{claimed.get(IDENTITY_SOURCE_NAME) or '?'}'). Two different records cannot share "
            "one name over there - one of them has to be renamed before this can sync.",
            kind="NAME-CONFLICT",
        )
        return None

    if claimed == ours:
        # It is ours already and the identity lookup missed it. Use it rather than failing the
        # record over a search index that was a moment behind the write.
        return target_id

    stamp = api_put(
        config, f"/api/resource/{segment(doctype)}/{segment(target_id)}", json=ours
    )
    if not stamp.ok:
        run and run.mismatch(
            doctype,
            name,
            f"the target's existing {target_id} carries no source identity and could not be "
            f"stamped with one - {stamp.message()}",
            kind="ADOPT-FAILED",
        )
        return None

    run and run.line(
        "ADOPTED",
        doctype,
        name,
        f"the target's existing {target_id} carried no source identity - claimed by this site, "
        "so later runs will update it instead of trying to create it",
    )
    return target_id


# The target-side half of the upsert (`kggk_receiver.py` in this app, deployed on KGGK).
RECEIVER = "gke_customization.gke_order_forms.doc_events.kggk_receiver"
_RECEIVER_TTL = 600
_RECEIVER_MISS_TTL = 120


def receiver_available(config):
    """Does the target run `kggk_receiver`, and so take an atomic, retry-safe upsert?

    Asked once and remembered - ten minutes for a yes, two for a no, so a target that has just
    been given the receiver starts using it soon after.
    """
    key = f"kggk_receiver::{host_of(config.to_site)}"
    try:
        cached = frappe.cache().get_value(key, expires=True)
    except Exception:
        cached = None
    if cached is not None:
        return bool(cint(cached))

    response = api_get(
        config,
        f"/api/method/{RECEIVER}.capabilities",
        timeout=PREFLIGHT_TIMEOUT,
        attempts=1,
    )
    available = bool(
        response.ok and (response.data.get("message") or {}).get("version")
    )
    try:
        frappe.cache().set_value(
            key,
            1 if available else 0,
            expires_in_sec=_RECEIVER_TTL if available else _RECEIVER_MISS_TTL,
        )
    except Exception:
        pass
    return available


@contextmanager
def _record_lock(config, doctype, name):
    """Let one worker on this site push a given record to a given target at a time.

    A plan job and a save can reach the same BOM together. Serialising them here keeps their
    pushes in order; the receiver makes the target safe on its own, but the REST fallback has
    only this to stop two creates racing.
    """
    if frappe.db.db_type == "postgres":
        yield True
        return
    import hashlib

    key = (
        "kggks:"
        + hashlib.sha1(
            f"{host_of(config.to_site)}|{doctype}|{name}".encode()
        ).hexdigest()
    )
    try:
        got = frappe.db.sql("select get_lock(%s, %s)", (key, 60))
        locked = bool(got and cint(got[0][0]) == 1)
    except Exception:
        locked = True  # cannot lock: fall back to the receiver / identity checks alone
        key = None
    try:
        yield locked
    finally:
        if key and locked:
            try:
                frappe.db.sql("select release_lock(%s)", (key,))
            except Exception:
                pass


def _send(
    config,
    doctype,
    name,
    data,
    lookup=None,
    run=None,
    clears=None,
    version=None,
    editor=None,
):
    """Upsert one record on the target, addressed by where it came from.

    Returns ``(response, action, target_name, blocked_fields)``.

    ``editor`` (from `_editor_of`) says who made the change here. The REST requests carry it so
    KGGK can credit that person instead of the API user these requests run as.

    When the target runs `kggk_receiver`, this is one atomic call there: it locks the record's
    origin, finds or creates it, and commits - so concurrent pushes and a retried 502 land on
    one record, and an older ``version`` never overwrites a newer one. Otherwise it is the REST
    sequence below, which cannot be atomic across two requests: creates are then never re-sent
    on their own, and an unclear answer is settled by asking the target.
    """
    data = dict(data)
    data.update(_identity_values(doctype, name))

    identified = ensure_identity_fields(config, doctype, run=run)

    with _record_lock(config, doctype, name) as locked:
        if not locked:
            return (
                Response(
                    error="another push of this record is still running here; it will be retried"
                ),
                "skipped",
                name,
                [],
            )
        if identified and receiver_available(config):
            return _send_via_receiver(
                config, doctype, name, data, clears, version, run, known_name=lookup
            )
        return _send_via_rest(
            config,
            doctype,
            name,
            data,
            lookup,
            run,
            clears,
            identified,
            editor=_editor_values(editor),
        )


# Who made the change being pushed. Not fields: KGGK reads them off the request (see
# `kggk_editor.credit_gk_editor` on KGGK) to credit that person in Modified By, Created By and the
# Version row, instead of the API user the request runs as. Frappe ignores keys that are not fields.
EDITOR_USER_KEY = "kggk_source_user"
EDITOR_OWNER_KEY = "kggk_source_owner"


def _editor_of(doc):
    """Who last saved this record here, and who created it.

    From the record, not the session: the push runs in a worker, or from the hourly reconcile, as
    Administrator. ``modified_by`` is whoever saved the version that is being sent.
    """
    return {"user": doc.modified_by, "owner": doc.owner}


def _editor_of_record(doctype, name):
    """`_editor_of` for a record known only by name. ``None`` if it is no longer here."""
    return frappe.db.get_value(
        doctype, name, ["modified_by as user", "owner"], as_dict=True
    )


def _editor_values(editor):
    """The request keys for ``editor``; empty when there is nobody to name."""
    if not editor or not editor.get("user"):
        return {}
    values = {EDITOR_USER_KEY: editor["user"]}
    if editor.get("owner"):
        values[EDITOR_OWNER_KEY] = editor["owner"]
    return values


def _send_via_receiver(
    config, doctype, name, data, clears, version, run=None, known_name=None
):
    """One call to the target's `upsert`. Safe to retry, so the transport's retries stay on."""
    policy = {
        "omit": sorted(_update_exclusions(doctype)),
        "clear": {k: v for k, v in (clears or {}).items() if k not in data},
    }
    table = COMPANY_DEFAULT_TABLES.get(doctype)
    if table and target_company():
        policy["merge_child"] = {table: "company"}

    response = api_post(
        config,
        f"/api/method/{RECEIVER}.upsert",
        json={
            "doctype": doctype,
            "source_site": data[IDENTITY_SOURCE_SITE],
            "source_name": str(name),
            "data": data,
            "source_version": str(version) if version else None,
            "policy": policy,
            # What the target called this record when it was last pushed. A record whose origin
            # stamp is missing there (pushed before identities existed) is found by this name
            # rather than created a second time - and a BOM's name is a series, so only the
            # recorded one can say which it was.
            "known_name": str(known_name) if known_name else None,
        },
    )
    if not response.ok:
        return response, "failed", name, []

    answer = response.data.get("message") or {}
    target_id = answer.get("name") or name
    action = answer.get("action") or "updated"
    if action == "stale":
        run and run.line(
            "STALE",
            doctype,
            name,
            "the target already holds a newer version of this record; left alone",
        )
    return (
        Response(status_code=200, data={"data": {"name": target_id}}),
        action,
        target_id,
        list(answer.get("blocked") or []),
    )


def _send_via_rest(
    config, doctype, name, data, lookup, run, clears, identified, editor=None
):
    """Lookup, then PUT or POST - for a target without the receiver.

    ``data`` already carries the identity stamp.

    ``editor`` (`_editor_values`) rides on every PUT and POST but is kept out of ``data``: it is
    not a field, so it must never count as a change or as a field the target refused.

    ``data`` is the create payload. An update sends it minus `_update_exclusions`, plus
    ``clears`` - the fields emptied here, see `explicit_clears` - so a removal reaches the
    target too.

    The record is looked up by its identity - the source site, doctype and name stamped on
    it - and *not* by its name, which means two different things on two sites. Three answers
    are possible and all three matter:

    * a name comes back  -> PUT that record, whatever it is called over there
    * nothing comes back -> POST, and remember what the target decides to call it
    * the question could not be answered -> refuse. Creating on the strength of a failed
      lookup is how a duplicate is made, and a duplicate BOM is not something the next run
      can tidy up.

    ``blocked_fields`` is non-empty only when the target has already submitted the record and
    would not let those fields change.
    """
    target_id = lookup
    if not target_id and identified:
        found = lookup_by_identity(config, doctype, name, run=run)
        if found is _LOOKUP_FAILED:
            return (
                Response(
                    error="could not determine whether this record already exists on the target"
                ),
                "skipped",
                name,
                [],
            )
        target_id = found

    if not target_id and not identified:
        # No identity on the target and no recorded name. Matching on our own name is exactly
        # the guess that overwrites an unrelated record, so this refuses instead - the
        # prefill button creates the identity fields and then it will go through.
        return (
            Response(
                error="the target has no source-identity fields, so this record cannot be "
                "matched safely - run Check / Prefill Target Site first"
            ),
            "skipped",
            name,
            [],
        )

    def update(target_id):
        """PUT the payload onto ``target_id``. ``None`` means it is no longer there."""
        excluded = _update_exclusions(doctype)
        update_data = {
            k: v
            for k, v in (clears or {}).items()
            if k not in data and k not in excluded
        }
        update_data.update({k: v for k, v in data.items() if k not in excluded})
        _merge_company_defaults(config, doctype, target_id, update_data, run=run)
        path = f"/api/resource/{segment(doctype)}/{segment(target_id)}"
        response = api_put(config, path, json={**update_data, **(editor or {})})

        if response.ok:
            return response, "updated", target_id, []

        # The target has submitted this record, so most of it is frozen over there. Sending
        # the whole payload would keep failing on the first frozen field forever. ERPNext
        # still lets a handful of fields change after submit - is_active and is_default on a
        # BOM among them - so send those and say plainly which ones could not move.
        #
        # This engine never submits anything itself: submitting is irreversible on someone
        # else's production site, and the REST route for it needs a full read-modify-write
        # that would overwrite the record if it went wrong. Records land as drafts and KGGK
        # submits them.
        if response.exc_type == "UpdateAfterSubmitError":
            return _submitted_update(
                config,
                doctype,
                target_id,
                path,
                update_data,
                response,
                run=run,
                editor=editor,
            )

        if not response.not_found:
            return response, "updated", target_id, []

        return None

    if target_id:
        updated = update(target_id)
        if updated is not None:
            return updated

        # It was there when we asked and is not there now - deleted mid-run. Fall through and
        # create it again rather than failing the record.
        run and run.line(
            "INFO", doctype, name, f"{target_id} vanished from the target, recreating"
        )

    # Create. Never re-sent on its own - not after a connection error, and not after a 5xx
    # either: a proxy can answer 502 for a create the target committed, and sending it again is
    # how one BOM became two. An unclear answer is settled by asking the target instead.
    response = api_post(
        config,
        f"/api/resource/{segment(doctype)}",
        json={**data, **(editor or {})},
        attempts=1,
    )

    # The target has a record of this name already and the identity lookup did not find it, so
    # it was put there by something that stamped no identity - the blocking hooks this engine
    # replaced, or a hand edit. Claim it and update it, rather than failing this record on
    # every run from now until somebody notices.
    if not response.ok and response.exc_type == "DuplicateEntryError" and identified:
        adopted = _adopt_same_named(config, doctype, name, run=run)
        if adopted:
            updated = update(adopted)
            if updated is not None:
                return updated

    unclear = response.error or (response.status_code or 0) >= 500
    if unclear and identified:
        settled = lookup_by_identity(config, doctype, name, run=run)
        if settled is not _LOOKUP_FAILED and settled:
            run and run.line(
                "RECOVERED",
                doctype,
                name,
                f"the create did land, as {settled}, despite the error",
            )
            return (
                Response(status_code=200, data={"data": {"name": settled}}),
                "created",
                settled,
                [],
            )

    assigned = ((response.data or {}).get("data") or {}).get("name") or name
    return response, "created", assigned, []


# The columns of a template's attribute row that decide which values a variant may carry.
#
# ERPNext checks a new variant against its *template's* rows, not against the Item Attribute:
# `Item.validate_variant` reads `numeric_values` off the template's row, and a row that is not
# numeric must find the value in the attribute's own list - which a numeric attribute does not
# have. So a template whose row was made numeric here after it went across refuses every new
# variant of it over there: "Attribute Value 7.0 is not valid for the selected attribute ...".
#
# Nothing else ever repairs that. An existing template is not pushed again before its variant,
# and an update never carries `attributes` (IMMUTABLE_ON_UPDATE).
TEMPLATE_ATTRIBUTE_FLAGS = ("numeric_values", "from_range", "to_range", "increment")


def align_template_attributes(config, doc, run):
    """Make the target's copy of ``doc``'s template accept the attributes ``doc`` carries.

    Only those attributes - they are what the target checks when it creates ``doc`` - and only
    in the direction of accepting more:

    * an attribute the target's template lacks is added with this site's settings, or the
      create fails with "Attribute ... is not valid for the selected template";
    * a numeric row here makes the target's row numeric, with the same range and increment;
    * a list row here leaves the target's row alone: a numeric row over there never consults a
      list, and turning it into one could only refuse more.

    One read per template per run (`run.template_cache`), and a write only when something
    differs. The write carries the `modified` it was read at, so it is refused rather than
    overwriting a template another worker corrected in between; that case is read again and
    retried once. Returns False when the template could not be read or corrected; the variant is
    pushed anyway, and the target has the last word.
    """
    template = doc.variant_of
    needed = list(
        dict.fromkeys(
            row.attribute
            for row in doc.get("attributes") or []
            if row.attribute and str(row.attribute_value or "").strip()
        )
    )
    if not needed:
        return True

    ours = {
        row.attribute: row
        for row in frappe.get_all(
            "Item Variant Attribute",
            filters={
                "parenttype": "Item",
                "parent": template,
                "attribute": ("in", needed),
            },
            fields=["attribute", *TEMPLATE_ATTRIBUTE_FLAGS],
        )
    }

    target_id = target_name_for("Item", template, host_of(config.to_site))
    cache = run.template_cache

    for attempt in range(2):
        data = cache.get(target_id)
        if data is None:
            response = api_get(config, f"/api/resource/Item/{segment(target_id)}")
            if not response.ok:
                run.mismatch(
                    "Item",
                    template,
                    f"could not read the target's {target_id} to check the attributes {doc.name} "
                    f"needs - {response.message()}",
                    kind="TEMPLATE-ATTRIBUTES",
                )
                return False
            data = cache[target_id] = (response.data or {}).get("data") or {}

        # A copy: the cached read must stay what the target holds until a write succeeds.
        rows = copy.deepcopy(data.get("attributes") or [])
        changes = _template_attribute_changes(rows, needed, ours)
        if not changes:
            return True

        # Every row, under the target's own row names. A PUT replaces the whole table, so a row
        # left out is a row deleted - and ERPNext refuses that for an attribute the variants still
        # use.
        body = {
            "attributes": [
                {
                    key: value
                    for key, value in row.items()
                    if key == "name" or key not in CHILD_EXCLUDE
                }
                for row in rows
            ]
        }
        if data.get("modified"):
            # Frappe's `check_if_latest` refuses the save if the template changed since this read.
            body["modified"] = data["modified"]

        put = api_put(config, f"/api/resource/Item/{segment(target_id)}", json=body)
        if put.ok:
            saved = (put.data or {}).get("data")
            if saved:
                cache[target_id] = saved
            else:
                cache.pop(target_id, None)
            run.line(
                "ALIGNED",
                "Item",
                template,
                f"the target's {target_id} now takes {doc.name}: {'; '.join(changes)}",
            )
            return True

        cache.pop(target_id, None)
        if put.exc_type == "TimestampMismatchError" and attempt == 0:
            continue

        run.mismatch(
            "Item",
            template,
            f"the target's {target_id} would refuse {doc.name} ({'; '.join(changes)}) and could "
            f"not be corrected - {put.message()}",
            kind="TEMPLATE-ATTRIBUTES",
        )
        return False


def _template_attribute_changes(rows, needed, ours):
    """Bring the target's template ``rows`` in line with ours for ``needed``, in place.

    Returns what changed, for the log. See `align_template_attributes` for the rules.
    """
    theirs = {row.get("attribute"): row for row in rows}
    changes = []
    for attribute in needed:
        source = ours.get(attribute)
        if not source:
            # Not on our own template either, so there is nothing to copy. The variant could not
            # have been saved here like that; the target's refusal is the honest answer.
            continue
        wanted = {field: source.get(field) for field in TEMPLATE_ATTRIBUTE_FLAGS}
        row = theirs.get(attribute)
        if row is None:
            rows.append({"attribute": attribute, **wanted})
            changes.append(f"added {attribute}")
        elif cint(source.numeric_values) and any(
            _value_differs(row.get(field), value) for field, value in wanted.items()
        ):
            row.update(wanted)
            changes.append(
                f"{attribute} numeric {flt(source.from_range)}-{flt(source.to_range)} "
                f"by {flt(source.increment)}"
            )
    return changes


def push_item(item_code, config, run, seen=None):
    """Create or update one Item on the target, attachments included."""
    seen = seen if seen is not None else set()
    if item_code in seen:
        return True
    seen.add(item_code)

    if not frappe.db.exists("Item", item_code):
        run.item_failed(item_code, "item does not exist on this site")
        return False

    doc = frappe.get_doc("Item", item_code)
    # Captured before the push, not after. If somebody saves this item while it is in flight,
    # storing the later timestamp would swallow their edit permanently; storing the version
    # we actually sent leaves the reconciler able to spot the difference next time round.
    sent_version = doc.modified

    target_host = host_of(config.to_site)

    # A variant cannot be created before its template exists on the target.
    if doc.get("variant_of"):
        template = doc.variant_of
        template_exists = api_exists(
            config, "Item", target_name_for("Item", template, target_host)
        )
        if template_exists is False:
            run.line(
                "INFO",
                "Item",
                item_code,
                f"template {template} missing on target, pushing it first",
            )
            run.items_total += 1
            push_item(template, config, run, seen=seen)
        elif template_exists and not target_name_if_known(
            "Item", item_code, target_host
        ):
            # There, but with the attribute rows it arrived with - see `align_template_attributes`.
            # Only before a create: an update never sends attributes, so they cannot refuse it.
            align_template_attributes(config, doc, run)

    allowed = get_target_fields(config, "Item", run=run)
    data, attachments = build_payload(doc, allowed, run=run, config=config)

    # Fields the target has and this site does not, so `build_payload` could not find them on
    # the doc. Added before the link pass, which is what turns our BOM name into theirs.
    for fieldname, value in target_only_values(run, "Item", item_code).items():
        if allowed is not None and fieldname not in allowed:
            run.mismatch(
                "Item",
                item_code,
                f"{fieldname} does not exist on the target yet - run Check / Prefill Target "
                "Site to create it",
                kind="FIELD-MISSING",
                once_key=f"targetonly::Item::{fieldname}",
            )
            run.unfinished("Item", item_code, f"{fieldname} not on the target yet")
            continue
        data[fieldname] = value

    blocking = _translate_child_links(
        config, doc, data, run, push_dependency=_dependency_pusher(config, run)
    )
    blocking += _strip_missing_links(config, doc, data, run, run.link_cache)
    if blocking:
        message = "required master(s) missing on target - " + "; ".join(blocking)
        run.item_failed(item_code, message)
        return False

    response, action, target_id, blocked = _send(
        config,
        "Item",
        item_code,
        data,
        lookup=target_name_if_known("Item", item_code, target_host),
        run=run,
        clears=explicit_clears(doc, allowed),
        version=sent_version,
        editor=_editor_of(doc),
    )
    if blocked:
        run.mismatch(
            "Item",
            item_code,
            f"the target has submitted this record, so {len(blocked)} field(s) could not be "
            "updated: "
            + ", ".join(blocked[:20])
            + (f" (+{len(blocked) - 20} more)" if len(blocked) > 20 else ""),
            kind="SUBMITTED-ON-TARGET",
        )
        run.unfinished(
            "Item",
            item_code,
            f"{len(blocked)} change(s) refused by the submitted record: "
            + ", ".join(blocked[:10]),
        )
    if not response.ok:
        message = response.message()
        run.item_failed(item_code, message)
        return False

    note = action
    if target_id != item_code:
        # Worth saying out loud: from here on the two sites know this record by different
        # names, and every later link to it has to use theirs.
        note = f"{action} as {target_id}"
        run.line("RENAMED", "Item", item_code, f"the target calls it {target_id}")

    if attachments:
        resolved = upload_all(config, attachments, "Item", target_id, run=run)
        not_sent = sorted(set(attachments) - set(resolved))
        if not_sent:
            run.unfinished(
                "Item",
                item_code,
                "attachment(s) not transferred: " + ", ".join(not_sent),
            )
        if resolved:
            # Its own save on KGGK, after the push: without the editor it would be the API user's,
            # and the last word in the item's history and Modified By.
            follow_up = api_put(
                config,
                f"/api/resource/Item/{segment(target_id)}",
                json={**resolved, **_editor_values(_editor_of(doc))},
            )
            if follow_up.ok:
                note = f"{note}, {len(resolved)} attachment(s)"
            else:
                run.mismatch(
                    "Item",
                    item_code,
                    f"attachment urls could not be set - {follow_up.message()}",
                )
                run.unfinished(
                    "Item",
                    item_code,
                    "attachment(s) uploaded but not linked: "
                    + ", ".join(sorted(resolved)),
                )
                note = f"{note}, attachments uploaded but not linked"

    # It is on the target now, so nothing later in this run may be told otherwise by a
    # lookup cached from before it was pushed. A variant is the case this exists for: the
    # template is pushed a few lines above, and if anything earlier in the run had already
    # asked whether that template existed - and been told no - the variant is then refused
    # for "variant_of: Item ... does not exist on target", leaving exactly the template
    # without its variant.
    run.link_cache[("Item", target_id)] = True
    run.link_cache[("Item", item_code)] = True

    run.item_ok(item_code, note, local_modified=sent_version, target_name=target_id)
    return True


def _dependency_pusher(config, run):
    """``(doctype, name) -> pushed?`` for a BOM a child row needs before its parent can go.

    Guarded against a cycle - a BOM that, through its rows, ends up needing itself - by the set
    of BOMs this run is in the middle of pushing; such a link is reported, not followed.
    """

    def push(doctype, name):
        if doctype != "BOM" or not name or name in run.bom_stack:
            return False
        if not frappe.db.exists("BOM", name):
            return False
        run.line("INFO", "BOM", name, "needed by a child row, pushing it first")
        run.boms_total += 1
        return push_bom(name, config, run)

    return push


def push_bom(bom_name, config, run):
    """Create or update one BOM on the target, attachments included."""
    if not frappe.db.exists("BOM", bom_name):
        run.bom_failed(bom_name, "BOM does not exist on this site")
        return False
    run.bom_stack.add(bom_name)
    try:
        return _push_bom(bom_name, config, run)
    finally:
        run.bom_stack.discard(bom_name)


def _push_bom(bom_name, config, run):
    doc = frappe.get_doc("BOM", bom_name)
    sent_version = doc.modified

    # A BOM cannot validate on the target without its finished-goods item. Batches are
    # assembled from Items and BOMs independently - "Sync Now" takes the oldest unsynced of
    # each - so the item a given BOM needs is very often not in the same batch. Pull it in
    # rather than failing the BOM for a reason the operator cannot act on.
    target_host = host_of(config.to_site)

    if (
        doc.get("item")
        and api_exists(config, "Item", target_name_for("Item", doc.item, target_host))
        is False
    ):
        run.line(
            "INFO",
            "BOM",
            bom_name,
            f"item {doc.item} missing on target, pushing it first",
        )
        run.items_total += 1
        push_item(doc.item, config, run)

    allowed = get_target_fields(config, "BOM", run=run)
    data, attachments = build_payload(doc, allowed, run=run, config=config)
    # Child rows first: a sub-assembly this BOM needs is pushed before it, so that by the time
    # the parent goes every component already has its name over there.
    blocking = _translate_child_links(
        config, doc, data, run, push_dependency=_dependency_pusher(config, run)
    )
    blocking += _strip_missing_links(config, doc, data, run, run.link_cache)
    if blocking:
        message = "required master(s) missing on target - " + "; ".join(blocking)
        run.bom_failed(bom_name, message)
        return False

    response, action, target_id, blocked = _send(
        config,
        "BOM",
        bom_name,
        data,
        lookup=target_name_if_known("BOM", bom_name, target_host),
        run=run,
        clears=explicit_clears(doc, allowed),
        version=sent_version,
        editor=_editor_of(doc),
    )
    if blocked:
        run.mismatch(
            "BOM",
            bom_name,
            f"the target has submitted this BOM, so {len(blocked)} field(s) could not be "
            "updated: "
            + ", ".join(blocked[:20])
            + (f" (+{len(blocked) - 20} more)" if len(blocked) > 20 else ""),
            kind="SUBMITTED-ON-TARGET",
        )
        # Never cancelled or amended to force it through - that is KGGK's decision. The change
        # stays visibly owed instead of the old recipe being stamped as the new version.
        run.unfinished(
            "BOM",
            bom_name,
            f"{len(blocked)} change(s) refused by the submitted BOM: "
            + ", ".join(blocked[:10]),
        )
    if not response.ok:
        message = response.message()
        run.bom_failed(bom_name, message)
        return False

    note = action
    if target_id != bom_name:
        # The common case for BOMs, not the exception. An item here carries Template,
        # Quotation, Sales Order and Manufacturing Process BOMs while KGGK receives only the
        # Template one, so the two sites' numbering almost never lines up.
        note = f"{action} as {target_id}"
        run.line("RENAMED", "BOM", bom_name, f"the target calls it {target_id}")

    if attachments:
        resolved = upload_all(config, attachments, "BOM", target_id, run=run)
        not_sent = sorted(set(attachments) - set(resolved))
        if not_sent:
            run.unfinished(
                "BOM", bom_name, "attachment(s) not transferred: " + ", ".join(not_sent)
            )
        if resolved:
            # Its own save on KGGK, after the push: carries the editor for the same reason as an Item's.
            follow_up = api_put(
                config,
                f"/api/resource/BOM/{segment(target_id)}",
                json={**resolved, **_editor_values(_editor_of(doc))},
            )
            if follow_up.ok:
                note = f"{note}, {len(resolved)} attachment(s)"
            else:
                run.mismatch(
                    "BOM",
                    bom_name,
                    f"attachment urls could not be set - {follow_up.message()}",
                )
                run.unfinished(
                    "BOM",
                    bom_name,
                    "attachment(s) uploaded but not linked: "
                    + ", ".join(sorted(resolved)),
                )

    run.link_cache[("BOM", target_id)] = True
    run.link_cache[("BOM", bom_name)] = True

    run.bom_ok(bom_name, note, local_modified=sent_version, target_name=target_id)
    return True


# One Manufacturing Plan can carry hundreds of distinct items - a real plan on this site
# selects 490 items and 490 BOMs. Pushing 980 records in a single job would run for the
# better part of an hour, exceed the job timeout, and lose the whole run's progress. Work
# is processed a chunk at a time and the remainder re-queued, so a run makes durable
# progress and a timeout costs one chunk instead of everything.
CHUNK_SIZE = 50
JOB_TIMEOUT = 3600

# A chunk stops here and hands the rest over, well before `JOB_TIMEOUT` can kill it.
#
# Fifty records is a chunk by count, and that is not the same as a chunk by time: a design with
# a large CAD attachment, or a target under load, can take minutes for one record. A chunk that
# runs into the job timeout is killed by RQ where it stands, and a killed chunk cannot close its
# own log - the run then sits at "Running" for ever with a half-filled progress bar, which is
# exactly the state three plans were found in. Stopping on the clock turns that kill into an
# ordinary chunk boundary, with the remainder queued and the log honest.
CHUNK_BUDGET_SECONDS = 20 * 60

# How often a running chunk writes what it has done so far.
#
# Counters and record rows are buffered in memory and were written only when the chunk ended.
# A worker killed mid-chunk - a deploy, a restart, an out-of-memory - therefore lost every
# record it had already pushed: the target had the items, and the log still said
# "0 synced, 0 failed" with no rows and no way to tell where it stopped. Flushing costs one
# save per ten records and turns a dead run from a mystery into a position.
FLUSH_EVERY = 10


def sync_records(
    items=None,
    boms=None,
    trigger="Manual",
    reference=None,
    totals=None,
    counters=None,
    chunk_index=0,
    run_id=None,
    log_name=None,
    deferred=None,
    expect_target=None,
    expect_fingerprint=None,
    copy_boms=None,
    generation=None,
):
    """Push a batch of Items and BOMs. The one entry point every trigger calls.

    Items go first, across chunks as well as within one: a BOM whose finished-goods item
    does not exist on the target cannot validate there. Each record is wrapped in a
    savepoint so one bad row cannot take the rest of the chunk down with it.
    """
    items = list(dict.fromkeys(items or []))
    boms = list(dict.fromkeys(boms or []))

    if in_reentrant_context():
        log_skip("push suppressed: already inside a sync or a bulk operation")
        return None

    config, reason = get_sync_config()
    if not config:
        log_skip(reason)
        return None

    # The settings are a Single, so they can be edited while this run is in flight - and a
    # run is a chain of jobs, each of which reads them afresh. Without this a twenty-chunk
    # run can be repointed halfway through and post the rest of a Manufacturing Plan into a
    # different company's site, recording Sync State rows that say it went somewhere it did
    # not. The run travels with the target it was queued for and refuses anything else.
    blocked = _wrong_target(config, expect_target, expect_fingerprint)
    if blocked:
        log_skip(blocked)
        if log_name:
            _abandon_run(log_name, blocked)
        return {"status": STATUS_FAILED, "error": blocked}

    # One question, once, instead of the same failure on every record in the run.
    company_ok, company_message = verify_target_company(config)
    if not company_ok:
        log_skip(company_message)
        if log_name:
            _abandon_run(log_name, company_message)
        return {"status": STATUS_FAILED, "error": company_message}

    if not items and not boms:
        return None

    # Handed to another worker since this job was queued - the supervisor re-sent it after this
    # one looked lost. The newer one owns the run; this one must not write a word of it.
    if log_name and generation is not None:
        current = cint(frappe.db.get_value(LOG_DOCTYPE, log_name, "generation"))
        if current != cint(generation):
            log_skip(
                f"run {log_name} belongs to generation {current} now; this worker stops"
            )
            return {"status": "Superseded"}

    # The plan rule, asked of the request this run was queued with - whoever queued it, and
    # however long ago. A Retry of an old log, a job queued before a deploy, a run re-sent by
    # the supervisor: each carries a list that was right once, and only `plan_permitted` says
    # whether it is right now. The first chunk only: later chunks carry what this run added
    # itself, such as the Copy BOM an item pulled in, which a plan does not name.
    skipped = []
    if chunk_index == 0:
        items, boms, skipped = plan_permitted(items, boms)

    if totals is None:
        totals = {"items": len(items), "boms": len(boms)}

    # Items first, then BOMs, filling one chunk.
    batch_items = items[:CHUNK_SIZE]
    rest_items = items[len(batch_items) :]
    bom_budget = max(CHUNK_SIZE - len(batch_items), 0)
    batch_boms = boms[:bom_budget]
    rest_boms = boms[len(batch_boms) :]

    run = SyncRun(
        trigger=trigger,
        reference=reference,
        config=config,
        counters=counters,
        chunk_index=chunk_index,
        log_name=log_name,
        deferred=deferred,
        log=LOG_ON_PROBLEM if trigger in SINGLE_RECORD_TRIGGERS else LOG_ALWAYS,
        copy_boms=copy_boms,
        generation=generation,
    )
    run.items_total = int(totals.get("items") or 0)
    run.boms_total = int(totals.get("boms") or 0)
    if chunk_index == 0:
        run.flush(STATUS_RUNNING)

    if skipped:
        # Said on the log, row by row, rather than dropped quietly: a retry that "completed"
        # with nothing to show for half its records would read exactly like a sync bug.
        for doctype, name in skipped:
            run.row(doctype, name, "Skipped", NOT_PLAN_LINKED, action="not sent")
        run.line("SKIP", None, None, f"{len(skipped)} record(s) {NOT_PLAN_LINKED}")
        if not items and not boms:
            return {"status": run.finish(), **run.counters()}
    if rest_items or rest_boms:
        run.line(
            "INFO",
            None,
            None,
            f"chunk {chunk_index + 1}: {len(batch_items)} item(s), {len(batch_boms)} BOM(s); "
            f"{len(rest_items)} item(s) and {len(rest_boms)} BOM(s) still queued",
        )

    items, boms = batch_items, batch_boms

    frappe.flags.in_kggk_sync = True
    loops_completed = False
    deadline = time.monotonic() + CHUNK_BUDGET_SECONDS
    out_of_time = False
    try:
        # One pair of queries for the chunk rather than one per item. See `copy_bom_map`.
        run.copy_bom.update(copy_bom_map(items))

        seen = set()
        for position, item_code in enumerate(items, start=1):
            if time.monotonic() > deadline:
                # Give the rest of this chunk back to the queue rather than letting the job
                # timeout take it. See `CHUNK_BUDGET_SECONDS`.
                rest_items = items[position - 1 :] + rest_items
                out_of_time = True
                break
            run.heartbeat()
            frappe.db.savepoint("kggk_item")
            try:
                push_item(item_code, config, run, seen=seen)
            except Exception as exc:
                frappe.db.rollback(save_point="kggk_item")
                run.item_failed(item_code, f"unexpected error: {exc}")
                frappe.log_error(
                    frappe.get_traceback(), f"KGGK sync: Item {item_code}"[:140]
                )
            if position % FLUSH_EVERY == 0:
                run.flush()
            if run.fenced:
                break

        # Always, whatever the count. Items and BOMs are the two halves of a run and they fail
        # for different reasons; knowing the items finished is most of the diagnosis when the
        # BOMs are what hangs.
        run.flush()

        if out_of_time:
            # Every BOM in this batch waits on an item this chunk did not get to. Pushing them
            # now would fail them all for a reason the next chunk is about to fix.
            rest_boms = boms + rest_boms
            boms = []

        # BOMs the items just pushed point at (Copy BOM) and that this run was not already
        # sending. Pushed here, in the same run, so the item's link has something to resolve
        # to - a BOM already on the target needs nothing.
        target_host = host_of(config.to_site)
        extra = [
            b
            for b in run.extra_boms
            if b not in boms
            and b not in rest_boms
            and not is_on_target("BOM", b, target_host)
        ]
        if extra:
            if out_of_time:
                rest_boms = rest_boms + extra
            else:
                boms = boms + extra
            totals["boms"] = int(totals.get("boms") or 0) + len(extra)
            run.boms_total += len(extra)
            run.line(
                "INFO",
                None,
                None,
                f"{len(extra)} Copy BOM(s) added to this run: {', '.join(extra[:10])}",
            )

        for position, bom_name in enumerate(boms, start=1):
            if time.monotonic() > deadline:
                rest_boms = boms[position - 1 :] + rest_boms
                out_of_time = True
                break
            if run.fenced:
                break
            run.heartbeat()
            frappe.db.savepoint("kggk_bom")
            try:
                push_bom(bom_name, config, run)
            except Exception as exc:
                frappe.db.rollback(save_point="kggk_bom")
                run.bom_failed(bom_name, f"unexpected error: {exc}")
                frappe.log_error(
                    frappe.get_traceback(), f"KGGK sync: BOM {bom_name}"[:140]
                )
            if position % FLUSH_EVERY == 0:
                run.flush()

        if out_of_time:
            run.line(
                "INFO",
                None,
                None,
                f"chunk {chunk_index + 1} reached its {CHUNK_BUDGET_SECONDS // 60}-minute budget; "
                f"{len(rest_items)} item(s) and {len(rest_boms)} BOM(s) handed to the next chunk",
            )

        if run.fenced:
            # Superseded mid-chunk. The new worker has the whole run; nothing more from here.
            log_skip(f"run {log_name} was handed to another worker; stopping")
            return {"status": "Superseded"}

        # The BOMs of this chunk now exist on the target, so the links that were dropped
        # because they did not - `Item.master_bom` above all - can be put back.
        frappe.db.savepoint("kggk_relink")
        try:
            _apply_deferred_links(config, run)
        except Exception as exc:
            frappe.db.rollback(save_point="kggk_relink")
            run.mismatch(
                None, None, f"the relink pass failed: {exc}", kind="RELINK-FAILED"
            )

        loops_completed = True
    finally:
        frappe.flags.in_kggk_sync = False
        if not loops_completed:
            # A chunk killed by the job timeout, or one that raised on its way out, still
            # reports what it learned. Silence here would look exactly like a clean run.
            #
            # It must also *close* the run. A bare `flush()` writes counters and progress but
            # not status - see `if status:` in `flush` - so this used to leave the log at
            # "Running" for ever, which no reaper under half an hour and no Retry button can
            # help with, because `retry_log` refuses a running log.
            #
            # Wrapped, because this runs while an exception is already on its way out - often
            # the job timeout itself. Raising here would replace that exception with this
            # one and lose what actually happened.
            try:
                run.problem(
                    "ABORTED",
                    None,
                    None,
                    "the chunk stopped before it finished - a job timeout, or the worker was "
                    "shut down. Press Retry Failed to queue what is left.",
                )
                run.finish(STATUS_PARTIAL if run.done else STATUS_FAILED)
            except Exception:
                frappe.logger("kggk_sync").exception(
                    "could not close the killed chunk's log"
                )

    if rest_items or rest_boms:
        # Every chunk reports its own problems. Only the last one used to, because `finish()`
        # is the only other caller of `report()` - so on a twenty-chunk run, nineteen chunks
        # of mismatches went nowhere but the log file.
        next_job = (
            f"kggk_sync::{run_id or reference or trigger}::chunk{chunk_index + 1}"
        )
        if run.log_name:
            # The supervisor asks the queue about the job the log names, so it must name the
            # job that is actually carrying the run now.
            try:
                frappe.db.set_value(
                    LOG_DOCTYPE, run.log_name, "job_id", next_job, update_modified=False
                )
            except Exception:
                frappe.logger("kggk_sync").exception(
                    f"could not record {next_job} on {run.log_name}"
                )
        run.flush()
        run.report()
        frappe.db.commit()
        # Hand the remainder to a fresh job. A distinct job_id per chunk is required:
        # deduplicate=True would otherwise reject the continuation, because the job queueing
        # it is itself still running under the base id. `run_id` is in the id too, so
        # re-pushing the same plan cannot collide with a chunk still pending from the
        # previous run and be silently dropped.
        try:
            frappe.enqueue(
                "gke_customization.gke_order_forms.doc_events.kggk_sync.sync_records",
                queue="long",
                timeout=JOB_TIMEOUT,
                job_id=next_job,
                deduplicate=True,
                items=rest_items,
                boms=rest_boms,
                trigger=trigger,
                reference=reference,
                totals=totals,
                counters=run.counters(),
                chunk_index=chunk_index + 1,
                run_id=run_id,
                log_name=run.log_name,
                deferred=run.deferred,
                expect_target=expect_target,
                expect_fingerprint=expect_fingerprint,
                copy_boms=run.copy_bom_overrides,
                generation=run.generation,
            )
        except Exception as exc:
            # The remainder lives only in these kwargs - it is never written down - so a lost
            # hand-off silently loses the rest of the run, and the log would sit at "Running"
            # with nothing to say why. Close it instead, and name what is owed: for a
            # Manufacturing Plan `retry_log` can re-derive the records from the plan itself.
            frappe.logger("kggk_sync").exception(
                f"could not queue chunk {chunk_index + 2}"
            )
            run.problem(
                "ABORTED",
                None,
                None,
                f"the next chunk could not be queued ({exc}), so {len(rest_items)} item(s) and "
                f"{len(rest_boms)} BOM(s) were not pushed. Press Retry Failed to queue them "
                "again.",
            )
            return {
                "status": run.finish(STATUS_PARTIAL if run.done else STATUS_FAILED),
                **run.counters(),
            }

        return {
            "status": "Running",
            **run.counters(),
            "remaining": len(rest_items) + len(rest_boms),
        }

    status = run.finish()
    return {"status": status, **run.counters()}


def _wrong_target(config, expect_target, expect_fingerprint):
    """The reason this run must not proceed against the current settings, or ``None``."""
    if expect_target and host_of(config.to_site) != expect_target:
        return SKIP_RETARGETED.format(expect_target, host_of(config.to_site))
    if expect_fingerprint and config.get("fingerprint") != expect_fingerprint:
        # Same host, different credentials. Worth stopping for on its own: a key that changed
        # mid-run usually means the target was repointed and back, or rotated under us.
        return (
            f"the KGGK settings changed after this run was queued (target {host_of(config.to_site)} "
            "is the same, but the credentials are not) - refusing to continue"
        )
    return None


def _abandon_run(log_name, reason):
    """Close a log for a run that refused to proceed, so it does not sit at Running."""
    try:
        problems = frappe.db.get_value(LOG_DOCTYPE, log_name, "problems") or ""
        frappe.db.set_value(
            LOG_DOCTYPE,
            log_name,
            {
                "status": STATUS_FAILED,
                "summary": reason,
                "ended_on": now_datetime(),
                "problems": (problems + f"\nABORTED       | - | - | {reason}")[
                    -MAX_REPORT_CHARS:
                ],
            },
        )
        frappe.db.commit()
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not close abandoned run {log_name}"
        )


# ---------------------------------------------------------------------------------
# DURABLE INTENT AND THE HAND-OFF TO THE QUEUE
# ---------------------------------------------------------------------------------
#
# A push is asked for inside somebody's transaction - an Item save, a plan submit, a button.
# Two things must both hold whatever redis does:
#
# * the request succeeds once its document has committed, and
# * the work it asked for is written down, so that if the queue never gets it something can
#   still find it and send it.
#
# So the intent is written in the caller's transaction - a Pending Sync State row for a single
# record, a Queued log carrying the full list for anything bigger - and the job is handed to
# the queue only after the commit, by a callback that swallows its own failures. If that
# hand-off is lost, the supervisor (`reap_stale_runs`) finds the intent and sends it again.

SYNC_METHOD = "gke_customization.gke_order_forms.doc_events.kggk_sync.sync_records"

# Triggers that push one record. Their durable intent is that record's Pending Sync State row,
# and they open a log only if something goes wrong.
SINGLE_RECORD_TRIGGERS = ("Item Update", "BOM Update")


def _safe_enqueue(job):
    """Put ``job`` on the queue. Never raises: the work it carries is already written down."""
    try:
        frappe.enqueue(**job)
        return True
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not queue {job.get('job_id')}; the request is recorded and will be re-sent"
        )
        return False


def _dispatch(**job):
    """Hand ``job`` to the queue once the current transaction commits.

    `enqueue_after_commit` would do the deferring, but an error inside its callback escapes the
    commit - after the document is saved - and the user is told a save failed that did not.
    This callback cannot raise.
    """
    try:
        frappe.db.after_commit.add(lambda: _safe_enqueue(job))
    except Exception:
        frappe.logger("kggk_sync").exception(f"could not schedule {job.get('job_id')}")


def _manifest(items, boms, copy_boms=None):
    return frappe.as_json(
        {"items": list(items), "boms": list(boms), "copy_boms": dict(copy_boms or {})},
        indent=None,
    )


def read_manifest(log_name):
    """What a run was asked to send, as written before it was queued, or ``None``."""
    raw = (
        frappe.db.get_value(LOG_DOCTYPE, log_name, "requested_records")
        if log_name
        else None
    )
    if not raw:
        return None
    try:
        data = frappe.parse_json(raw)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _open_queued_log(
    log_name, items, boms, trigger, reference, config, job_id, copy_boms=None
):
    """The run's log, Queued, carrying everything it owes. Returns its name.

    Written in the caller's transaction, so it commits with the plan or the button press that
    asked for the run. Before this, the list of records lived only in the queued job: a lost
    hand-off lost the list, and nothing could say what had been owed.
    """
    values = {
        "requested_records": _manifest(items, boms, copy_boms),
        "job_id": job_id,
        "generation": 1,
        "items_total": len(items),
        "boms_total": len(boms),
    }
    try:
        if log_name:
            frappe.db.set_value(LOG_DOCTYPE, log_name, values)
            return log_name
        doc = frappe.get_doc(
            {
                "doctype": LOG_DOCTYPE,
                "trigger": trigger if trigger in TRIGGERS else "Manual",
                "reference": str(reference or "")[:140],
                "target_site": config.to_site,
                "status": STATUS_QUEUED,
                **values,
            }
        )
        doc.insert(ignore_permissions=True)
        return doc.name
    except Exception:
        frappe.logger("kggk_sync").exception("could not write the run's request down")
        return log_name


def enqueue_sync(
    items=None,
    boms=None,
    trigger="Manual",
    reference=None,
    job_id=None,
    log_name=None,
    copy_boms=None,
):
    """Write the request down and queue it after commit. Never blocks or fails the caller.

    ``copy_boms`` is the triggering plan's ``item_code -> Copy BOM``, when a plan started this.
    """
    items = list(dict.fromkeys(items or []))
    boms = list(dict.fromkeys(boms or []))
    if not items and not boms:
        return False

    if in_reentrant_context():
        return False

    config, reason = get_sync_config()
    if not config:
        log_skip(reason)
        return False

    job_id = job_id or f"kggk_sync::{trigger}::{reference or ''}"
    generation = None
    if trigger not in SINGLE_RECORD_TRIGGERS:
        log_name = _open_queued_log(
            log_name, items, boms, trigger, reference, config, job_id, copy_boms
        )
        generation = 1 if log_name else None

    _dispatch(
        method=SYNC_METHOD,
        queue="long",
        timeout=JOB_TIMEOUT,
        job_id=job_id,
        deduplicate=True,
        items=items,
        boms=boms,
        trigger=trigger,
        reference=reference,
        run_id=frappe.generate_hash(length=8),
        log_name=log_name,
        # Bound here, where the target is known to be the one the caller decided on.
        expect_target=host_of(config.to_site),
        expect_fingerprint=config.get("fingerprint"),
        copy_boms=copy_boms or None,
        generation=generation,
    )
    return True


# ============================================================================
# MANUFACTURING PLAN ENTRY POINTS
# ============================================================================

# The setting types that make a design KGGK's to make, newest name first.
#
# This is an Attribute Value, and it gets renamed: it was "Close Setting", then "Close", and
# is now "Nova Glow". The old names stay because a rename of the master does not rewrite the
# thousands of Items already carrying the previous value - and an Item that silently stopped
# being eligible would look exactly like the sync being broken, with nothing anywhere saying
# why. Drop a name from this tuple only once no Item still holds it:
#
#     select setting_type, count(*) from tabItem group by setting_type;
#
# One tuple rather than a literal in two places, so the next rename is one line.
ELIGIBLE_SETTING_TYPES = ("Nova Glow", "Close", "Close Setting")


def nova_glow_items(item_codes):
    """The subset of ``item_codes`` whose Item carries an eligible setting type. One query."""
    codes = [c for c in dict.fromkeys(item_codes or []) if c]
    if not codes:
        return set()
    return set(
        frappe.get_all(
            "Item",
            filters={
                "name": ("in", codes),
                "setting_type": ("in", ELIGIBLE_SETTING_TYPES),
            },
            pluck="name",
        )
    )


# The plan rows that send work to KGGK: submitted, and subcontracted.
SUBCONTRACTED_PLAN_ROWS = {
    "parenttype": "Manufacturing Plan",
    "docstatus": 1,
    "subcontracting": 1,
}

NOT_PLAN_LINKED = "not sent - no submitted Manufacturing Plan links it on a Nova Glow subcontracting row"


def plan_linked(doctype, names):
    """Which of these records a submitted Manufacturing Plan sends to KGGK.

    The gate for a *later change*. A record is linked when a submitted plan names it on a
    subcontracting row whose Item is Nova Glow - the rows `_records_from_plan_rows` sends:

    * an Item: the row's item, or the template of one, because a variant takes its template
      across with it;
    * a BOM: the row's Manufacturing BOM or Copy BOM.

    Being on KGGK is not enough on its own. A record that got there any other way - the old
    save hook pushed every Nova Glow design - is not KGGK's to keep in step.
    """
    names = [n for n in dict.fromkeys(names or []) if n]
    if not names or doctype not in MAPPED_DOCTYPES:
        return set()

    if doctype == "Item":
        # The row item each asked-about name can be vouched for by: itself, or a variant of it.
        vouched_by = {name: {name} for name in names}
        for variant in frappe.get_all(
            "Item", filters={"variant_of": ("in", names)}, fields=["name", "variant_of"]
        ):
            vouched_by.setdefault(variant.name, set()).add(variant.variant_of)

        row_items = frappe.get_all(
            "Manufacturing Plan Table",
            filters={**SUBCONTRACTED_PLAN_ROWS, "item_code": ("in", list(vouched_by))},
            pluck="item_code",
        )
        linked = set()
        for item_code in nova_glow_items(row_items):
            linked |= vouched_by[item_code]
        return linked

    columns = ["manufacturing_bom"]
    if _copy_bom_source_ready():
        columns.append(COPY_BOM_SOURCE[1])

    rows = []
    for column in columns:
        rows += frappe.get_all(
            "Manufacturing Plan Table",
            filters={**SUBCONTRACTED_PLAN_ROWS, column: ("in", names)},
            fields=["item_code", f"{column} as bom"],
        )
    eligible = nova_glow_items(row.item_code for row in rows)
    return {row.bom for row in rows if row.item_code in eligible}


def plan_permitted(items, boms):
    """``(items, boms, skipped)``: the part of a request the plan rule lets through, and the rest.

    The same rule as every entry point (`plan_linked`), asked again of a list that was written
    down earlier - an old log's failed rows, a manifest, a job queued before a deploy. That list
    is evidence of what was once wanted, not of what a plan links now. ``skipped`` is
    ``[(doctype, name), ...]`` so the caller can say what it left out.
    """
    items = [n for n in dict.fromkeys(items or []) if n]
    boms = [n for n in dict.fromkeys(boms or []) if n]
    linked_items = plan_linked("Item", items)
    linked_boms = plan_linked("BOM", boms)
    skipped = [("Item", n) for n in items if n not in linked_items]
    skipped += [("BOM", n) for n in boms if n not in linked_boms]
    return (
        [n for n in items if n in linked_items],
        [n for n in boms if n in linked_boms],
        skipped,
    )


def _records_from_plan_rows(rows):
    """``(items, boms, copy_boms)`` for the Nova Glow subcontracting rows of one or more plans.

    The one collector for every route that turns plan rows into work - the submit, the prefill
    and a retry - so all of them send the same dependency set. Each of them used to have its own
    copy, and the prefill's never learned about Copy BOM.

    A row goes to KGGK only when it is subcontracted *and* its Item is Nova Glow. Any other row
    sends nothing: not the item and not its BOMs, because a BOM on the target whose item never
    arrived has nothing to belong to.

    ``copy_boms`` is ``item_code -> Copy BOM``; within one plan the last row for an item wins.
    Ordered dicts rather than list membership: a real plan has hundreds of rows, and `x in list`
    per row made this quadratic.
    """
    rows = [row for row in rows or [] if cint(row.get("subcontracting"))]
    eligible = nova_glow_items(row.get("item_code") for row in rows)

    items, boms, copy_boms, skipped = {}, {}, {}, {}

    for row in rows:
        item_code = row.get("item_code")
        if item_code not in eligible:
            skipped.setdefault(
                item_code or f"{row.get('parent') or '-'} row {row.get('idx')}", None
            )
            continue

        items.setdefault(item_code, None)

        bom_name = row.get("manufacturing_bom")
        if bom_name:
            boms.setdefault(bom_name, None)
        else:
            # The plan throws on submit when a row has no manufacturing_bom, so this should
            # be unreachable. Say so rather than quietly pushing an item with no BOM.
            frappe.logger("kggk_sync").warning(
                f"{row.get('parent') or '-'}: subcontracting row {row.get('idx')} has no "
                "manufacturing_bom"
            )

        # The Copy BOM is a different record from the Manufacturing BOM - the origin the row
        # was raised from, and the one `Item.custom_copy_bom` points at on the target. It has
        # to be pushed too, or that link has nothing to resolve to and the item lands on KGGK
        # pointing at whatever BOM happens to share the name over there.
        copy_bom = row.get("copy_bom")
        if copy_bom:
            boms.setdefault(copy_bom, None)
            copy_boms[item_code] = copy_bom

    if skipped:
        log_skip(
            f"subcontracting row(s) not sent - setting type is not "
            f"{' / '.join(ELIGIBLE_SETTING_TYPES)}: {', '.join(skipped)}",
            "Item",
        )

    return list(items), list(boms), copy_boms


def collect_plan_records(doc):
    """``(items, boms, copy_boms)`` for the subcontracting rows of a Manufacturing Plan."""
    return _records_from_plan_rows(doc.get("manufacturing_plan_table"))


def collect_records(doc):
    """Return ``(items, boms)`` for the subcontracting rows of a Manufacturing Plan."""
    items, boms, _copy_boms = collect_plan_records(doc)
    return items, boms


def on_submit(doc, method=None):
    """Queue the push. Submitting must never be slowed, blocked or rolled back by it.

    Everything is inside the try on purpose. ``enqueue_after_commit`` only defers the moment
    the job is handed to a worker - ``frappe.enqueue`` still opens the redis connection and
    runs its queue-size check synchronously, inside the submit transaction. An unreachable
    redis or a full queue would otherwise raise straight through ``doc.submit()`` and lose
    the plan, which is the one outcome this feature must never cause.
    """
    try:
        items, boms, copy_boms = collect_plan_records(doc)
        if not items and not boms:
            return

        config, reason = get_sync_config()
        if not config:
            log_skip(reason, "Manufacturing Plan", doc.name)
            return

        enqueue_sync(
            items=items,
            boms=boms,
            trigger="Manufacturing Plan",
            reference=doc.name,
            job_id=f"kggk_plan::{doc.name}",
            copy_boms=copy_boms,
        )
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not queue the KGGK push for {doc.name}"
        )


def sync_plan_now(plan_name):
    """Run the push inline. For ``bench execute`` and tests, not for a request."""
    doc = frappe.get_doc("Manufacturing Plan", plan_name)
    items, boms, copy_boms = collect_plan_records(doc)
    return sync_records(
        items=items,
        boms=boms,
        trigger="Manufacturing Plan",
        reference=plan_name,
        copy_boms=copy_boms,
    )


# ============================================================================
# ITEM AND BOM ENTRY POINTS
# ============================================================================
#
# These replace the `before_validate` hooks in `doc_events/item.py`, which pushed to KGGK
# synchronously with `requests` and called `frappe.throw` on any API error - so an
# unreachable KGGK site aborted the local save. Nothing below can do that: the whole body
# is inside a try, and the push itself happens in a background job.


def _on_master_update(doc):
    """Queue a push for one Item or BOM. Never blocks, slows or fails the save.

    A later edit goes across when both hold:

    * a submitted Manufacturing Plan still links it on a Nova Glow subcontracting row
      (`plan_linked`). A record on KGGK that no such plan sent is not kept in step; and
    * KGGK already has the record - the whole of "transfer later changes", and why Sync State
      exists. A record with no Sync State row may still be there, created by hand on KGGK before
      this sync went live, so that case is asked about in the background (`adopt_and_update`).

    A save never *creates* a record on KGGK. That happens only when a Manufacturing Plan is
    submitted with the record on a Nova Glow subcontracting row (`on_submit`), or from the
    Prefill and Retry buttons, which read the same rows. The old hooks also pushed every Nova
    Glow Item and Template BOM on its first save, so an Order that created a design put it on
    KGGK before any plan had asked for it.
    """
    try:
        if in_reentrant_context():
            return

        # The cheapest gate first. On a site with the switch off this is one cached read on
        # every Item and BOM save, instead of five field reads and a password decrypt.
        if not is_sync_enabled():
            return

        config, reason = get_sync_config()
        if not config:
            log_skip(reason, doc.doctype, doc.name)
            return

        # The one switch that governs saving. Off means a save sends nothing at all, not even
        # an edit to a record KGGK already holds.
        if not cint(setting("sync_updates", 1)):
            return

        target_host = host_of(config.to_site)
        if doc.name not in plan_linked(doc.doctype, [doc.name]):
            log_skip(NOT_PLAN_LINKED, doc.doctype, doc.name)
            return

        if not is_on_target(doc.doctype, doc.name, target_host):
            # No Sync State row: KGGK may still hold it - created there by hand before this sync
            # went live. Asking means HTTP, which never runs inside a save, so it is queued.
            _queue_probe(doc.doctype, doc.name, target_host)
            return

        # Durable intent, written before the queue is touched. `frappe.enqueue` can refuse -
        # redis unreachable, or `deduplicate` declining because a job with this id is already
        # running, in which case the *current* edit is simply dropped - and an exception here
        # is swallowed so the save cannot fail. Without this row nothing would remember that a
        # push was ever wanted: the reconciler joins on Sync State, so a record with no row is
        # invisible to it forever.
        mark_state(doc.doctype, doc.name, "Pending", target_host)

        key = "items" if doc.doctype == "Item" else "boms"
        enqueue_sync(
            **{key: [doc.name]},
            trigger=f"{doc.doctype} Update",
            reference=doc.name,
            # Ten rapid saves of the same item collapse into at most two jobs: the one
            # running and the one queued behind it.
            job_id=f"kggk_{doc.doctype.lower()}::{doc.name}",
        )
    except Exception:
        # `enqueue_after_commit` defers the handoff, but `frappe.enqueue` still opens redis
        # and runs its queue-size check synchronously. An unreachable redis would otherwise
        # raise straight through `doc.save()` - the exact failure this rewrite exists to end.
        frappe.logger("kggk_sync").exception(
            f"could not queue the KGGK push for {doc.doctype} {doc.name}"
        )


def item_on_update(doc, method=None):
    _on_master_update(doc)


def bom_on_update(doc, method=None):
    """Also hooked on ``on_update_after_submit``.

    BOMs here are submitted, and Frappe runs ``on_update`` for a save and a submit but a
    *different* hook for an edit after submit. Registering only the first would mean
    post-submit BOM edits never reach KGGK - which is most BOM edits.
    """
    _on_master_update(doc)


# ============================================================================
# RECORDS KGGK HOLDS THAT THIS SITE NEVER SENT
# ============================================================================

# Before this sync went live, Items and BOMs were made by hand on KGGK. This site has no Sync
# State row for them, so `is_on_target` says no and their edits were never sent. A plan-linked
# record without a row is therefore asked about on its next save: if KGGK holds it - by identity,
# or by the same name and nothing claiming it - it is adopted and the edit goes across.

PROBE_METHOD = "gke_customization.gke_order_forms.doc_events.kggk_sync.adopt_and_update"

# A record KGGK answered "not there" for is not asked about again on every save for this long.
ABSENT_TTL = 3600

NOT_ON_TARGET = "not on KGGK - a save never creates a record there"


def _absent_key(doctype, name, target_host):
    return f"kggk_sync::absent::{target_host}::{doctype}::{name}"


def _queue_probe(doctype, name, target_host):
    """Ask KGGK about this record after the save commits, unless it recently said "not there"."""
    if frappe.cache().get_value(_absent_key(doctype, name, target_host), expires=True):
        return
    _dispatch(
        method=PROBE_METHOD,
        queue="long",
        job_id=f"kggk_probe::{doctype}::{name}",
        deduplicate=True,
        doctype=doctype,
        name=name,
    )


def adopt_and_update(doctype, name):
    """Background half of a save: if KGGK holds this record, claim it and send the edit.

    Never creates anything on KGGK, and never raises - whatever goes wrong is logged and the
    record simply stays unsent, exactly as before this existed.
    """
    try:
        if in_reentrant_context() or doctype not in MAPPED_DOCTYPES:
            return

        config, reason = get_sync_config()
        if not config:
            log_skip(reason, doctype, name)
            return

        target_host = host_of(config.to_site)
        if not is_on_target(doctype, name, target_host):
            target_name = _find_existing_on_target(config, doctype, name, target_host)
            if not target_name:
                return
            mark_state(doctype, name, "Pending", target_host, target_name=target_name)

        key = "items" if doctype == "Item" else "boms"
        enqueue_sync(
            **{key: [name]},
            trigger=f"{doctype} Update",
            reference=name,
            job_id=f"kggk_{doctype.lower()}::{name}",
        )
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not check KGGK for {doctype} {name}"
        )


def _find_existing_on_target(config, doctype, name, target_host):
    """What KGGK calls this record if it already holds it, adopting a hand-made one; else ``None``.

    * By identity: an earlier run sent it and this site lost the Sync State row.
    * By the same name, unclaimed: made by hand on KGGK. A BOM must also be for the same Item,
      because BOM names are numbered per site and the same name can be a different BOM there.
      `_adopt_same_named` stamps it as ours, and refuses one that another site claims.
    """
    found = lookup_by_identity(config, doctype, name)
    if found is _LOOKUP_FAILED:
        return None
    if found:
        return found

    response = api_get(config, f"/api/resource/{segment(doctype)}/{segment(name)}")
    if response.not_found:
        frappe.cache().set_value(
            _absent_key(doctype, name, target_host), 1, expires_in_sec=ABSENT_TTL
        )
        log_skip(NOT_ON_TARGET, doctype, name)
        return None
    if not response.ok:
        log_skip(f"could not ask KGGK about it - {response.message()}", doctype, name)
        return None

    if doctype == "BOM":
        theirs = ((response.data or {}).get("data") or {}).get("item")
        ours = frappe.db.get_value("BOM", name, "item")
        if theirs != ours:
            log_skip(
                f"KGGK's {name} is a BOM for {theirs or '?'}, not {ours} - a different BOM under "
                "the same name, so it is not updated",
                doctype,
                name,
            )
            return None

    adopted = _adopt_same_named(config, doctype, name)
    if not adopted:
        log_skip(
            "KGGK holds a record under this name that could not be claimed",
            doctype,
            name,
        )
    return adopted


# ============================================================================
# REVISE FIELD
# ============================================================================

# Revise Field changes a variant's attribute rows with `frappe.db.set_value`, so the Item is never
# saved: `item_on_update` never fires and the Item's `modified` never moves for the reconciler.
# An Item push would not carry them anyway - `attributes` is in IMMUTABLE_ON_UPDATE, because a
# normal save on KGGK refuses attribute changes once the variant has stock. So the revision
# itself goes across: KGGK runs the same Revise Field, which applies it the same way.

REVISE_FIELD_METHOD = (
    "gke_customization.gke_order_forms.doc_events.kggk_sync.push_revise_field"
)


def _report_revise_field_error(stage, name):
    """An error nobody planned for, in queueing ("queue") or sending ("push"). It goes to the Error
    Log as well as the bench log: a revision that never reached KGGK must not go unnoticed. Never
    raises - the save, or the job, is not worth failing over the report."""
    frappe.logger("kggk_sync").exception(
        f"could not {stage} Revise Field {name} for KGGK"
    )
    try:
        frappe.log_error(
            frappe.get_traceback(), f"KGGK sync: Revise Field {name} ({stage})"[:140]
        )
    except Exception:
        pass


def _open_revise_field_log(name, config, job_id):
    """The push's KGGK Sync Log, Queued, written in the save's own transaction.

    Written at save so the revision is visible before any worker picks it up, and so a hand-off
    that is lost leaves a log for `reap_stale_runs` to close instead of nothing. A second save
    while the first is still queued reuses that log: the job id is deduplicated, so a second log
    would have no job behind it.
    """
    try:
        existing = frappe.db.get_value(
            LOG_DOCTYPE,
            {"trigger": "Revise Field", "reference": name, "status": STATUS_QUEUED},
            "name",
        )
        if existing:
            return existing
        doc = frappe.get_doc(
            {
                "doctype": LOG_DOCTYPE,
                "trigger": "Revise Field",
                "reference": name,
                "target_site": config.to_site,
                "status": STATUS_QUEUED,
                "job_id": job_id,
                "generation": 1,
                "items_total": 1,
            }
        )
        doc.insert(ignore_permissions=True)
        return doc.name
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not open the KGGK Sync Log for Revise Field {name}"
        )
        return None


def _close_revise_field_log(log_name, status, summary):
    """End a queued log whose push stopped before a run took it over. Never raises."""
    if not log_name:
        return
    try:
        frappe.db.set_value(
            LOG_DOCTYPE,
            log_name,
            {
                "status": status,
                "summary": summary[:500],
                "ended_on": now_datetime(),
                "progress": 100.0,
            },
        )
    except Exception:
        frappe.logger("kggk_sync").exception(f"could not close {log_name}")


def _settle_revise_field_state(name, status, note):
    """Give a Revise Field's Pending Sync State rows an ending when the push stopped before a run
    could: the run's own `mark_state` does it otherwise. Only Pending rows - one a run has
    already settled is not touched. Never raises."""
    try:
        frappe.db.set_value(
            STATE_DOCTYPE,
            {
                "record_doctype": "Revise Field",
                "record_name": name,
                "status": "Pending",
            },
            {"status": status, "last_error": str(note or "")[:500]},
        )
    except Exception:
        frappe.logger("kggk_sync").exception(
            f"could not settle the Sync State of Revise Field {name}"
        )


def queue_revise_field(doc):
    """Revise Field ``on_update``: write the push down and queue it after commit.

    Saving writes a Pending Sync State row and a Queued KGGK Sync Log in the save's transaction,
    then hands the push to the queue - the way an Item save does. Never fails the save.

    Not limited to plan-linked items like an Item save: a revision is a deliberate change to an
    item KGGK already holds, and `push_revise_field` checks that it does.
    """
    from gke_customization.gke_order_forms.doctype.revise_field.revise_field import (
        revise_field_values,
    )

    try:
        if (
            in_reentrant_context()
            or not is_sync_enabled()
            or not cint(setting("sync_updates", 1))
        ):
            return
        if not doc.item or not revise_field_values(doc):
            return

        config, reason = get_sync_config()
        if not config:
            log_skip(reason, "Revise Field", doc.name)
            return

        job_id = f"kggk_revise_field::{doc.name}"
        mark_state("Revise Field", doc.name, "Pending", host_of(config.to_site))
        log_name = _open_revise_field_log(doc.name, config, job_id)
        _dispatch(
            method=REVISE_FIELD_METHOD,
            queue="long",
            job_id=job_id,
            deduplicate=True,
            name=doc.name,
            log_name=log_name,
        )
    except Exception:
        _report_revise_field_error("queue", doc.name)


# How many times one job sends a Revise Field that was saved again while it was running.
REVISE_FIELD_MAX_PASSES = 3


def push_revise_field(name, log_name=None, _pass=1):
    """Send the Revise Field to KGGK; then again if it was saved again while that ran.

    The job id is deduplicated, and a running job counts as already there: a save made while the
    push is running queues nothing, and the push has read its values by then. So when it ends it
    looks at `modified` again and, if the Revise Field moved, sends it once more - using the log
    that second save queued. Bounded by `REVISE_FIELD_MAX_PASSES`.
    """
    sent = _push_revise_field_once(name, log_name)
    if not sent or _pass >= REVISE_FIELD_MAX_PASSES:
        return
    try:
        # End this job's snapshot first, or a save committed meanwhile cannot be seen.
        frappe.db.commit()
        current = frappe.db.get_value("Revise Field", name, "modified")
        if current and current != sent:
            follow = frappe.db.get_value(
                LOG_DOCTYPE,
                {"trigger": "Revise Field", "reference": name, "status": STATUS_QUEUED},
                "name",
            )
            push_revise_field(name, log_name=follow, _pass=_pass + 1)
    except Exception:
        _report_revise_field_error("push", name)


def _push_revise_field_once(name, log_name=None):
    """One send of the Revise Field to KGGK, against KGGK's name for the item.

    Returns the `modified` of the Revise Field it read, or None when it sent nothing.

    Every attribute field the revision sets is sent, not only the ones that changed here, so
    saving the Revise Field again re-sends it; KGGK's own `validate` writes only rows that differ.

    The outcome is kept in two places. The KGGK Sync Log queued at save is completed - Completed,
    or Failed with the reason, with one row for the Item. The Revise Field's own Sync State row
    goes from Pending to Synced or Failed. That row is for looking at only: the reconciler and the
    pending re-sender read Item and BOM rows, so a resend is a save of the Revise Field. The
    Item's own Sync State is left alone: an Item push cannot carry attributes, so marking it
    failed would only send the reconciler after something it cannot fix.
    """
    from gke_customization.gke_order_forms.doctype.revise_field.revise_field import (
        revise_field_values,
    )

    run = site = item = sent = None
    try:
        if in_reentrant_context():
            return

        config, reason = get_sync_config()
        if not config:
            log_skip(reason, "Revise Field", name)
            _close_revise_field_log(log_name, STATUS_FAILED, f"Not sent: {reason}")
            _settle_revise_field_state(name, "Failed", f"Not sent: {reason}")
            return
        site = host_of(config.to_site)

        doc = frappe.get_doc("Revise Field", name)
        item = doc.item
        values = revise_field_values(doc)
        if not item or not values:
            _close_revise_field_log(
                log_name, STATUS_COMPLETED, "Nothing to send: no attribute is set."
            )
            _settle_revise_field_state(
                name, "Synced", "Nothing to send: no attribute is set."
            )
            return
        sent = doc.get("modified")

        run = SyncRun(
            trigger="Revise Field",
            reference=name,
            config=config,
            log_name=log_name,
            log=LOG_ALWAYS,
        )
        run.items_total = 1
        run.flush(STATUS_RUNNING)
        action = f"Revise Field {name}"

        def failed(message, target_item=None):
            run.mismatch("Item", item, message, kind="REVISE-FIELD")
            run.row("Item", item, "Failed", message, action=action)
            run.items_failed += 1
            mark_state(
                "Revise Field",
                name,
                "Failed",
                site,
                error=message,
                target_name=target_item,
            )
            run.finish(STATUS_FAILED)

        # KGGK's name for the item, which need not be ours: Sync State first, then KGGK itself, by
        # the source identity stamped on the item it holds. Never the same name by assumption.
        target_item = target_name_if_known("Item", item, site)
        if not target_item:
            found = lookup_by_identity(config, "Item", item, run=run)
            if found is _LOOKUP_FAILED:
                failed(
                    f"Revise Field {name}: could not ask KGGK which item came from {item}"
                )
                return sent
            target_item = found
        if not target_item:
            note = "item not on KGGK - it takes its attributes when it is created there"
            log_skip(note, "Revise Field", name)
            run.row("Item", item, "Skipped", note, action=action)
            mark_state(
                "Revise Field", name, "Synced", site, error=note, local_modified=sent
            )
            run.finish(STATUS_COMPLETED)
            return sent

        company_ok, company_message = verify_target_company(config, run=run)
        if not company_ok:
            failed(company_message, target_item)
            return sent

        response = api_post(
            config, "/api/resource/Revise Field", json={"item": target_item, **values}
        )
        if not response.ok:
            failed(
                f"Revise Field {name} could not be applied to KGGK's {target_item} - {response.message()}",
                target_item,
            )
            return sent

        message = f"{name} applied to KGGK's {target_item}: {', '.join(sorted(values))}"
        run.line("REVISED", "Item", item, message)
        run.row("Item", item, "Synced", message, action=action)
        run.items_synced += 1
        mark_state(
            "Revise Field",
            name,
            "Synced",
            site,
            target_name=target_item,
            local_modified=sent,
        )
        run.finish(STATUS_COMPLETED)
        return sent
    except Exception as exc:
        _report_revise_field_error("push", name)
        message = f"unexpected error: {exc}"
        if site:
            mark_state("Revise Field", name, "Failed", site, error=message)
        else:
            _settle_revise_field_state(name, "Failed", message)
        if run:
            try:
                run.row(
                    "Item",
                    item or "-",
                    "Failed",
                    message,
                    action=f"Revise Field {name}",
                )
                run.items_failed += 1
                run.finish(STATUS_FAILED)
            except Exception:
                frappe.logger("kggk_sync").exception(
                    f"could not finish the log for Revise Field {name}"
                )
        else:
            _close_revise_field_log(log_name, STATUS_FAILED, message)


# ============================================================================
# THE HOURLY RECONCILER
# ============================================================================

# What one scheduled pass is allowed to queue. At CHUNK_SIZE=50 this is four chunks, which
# finishes long before the next hour, so passes cannot overlap into a pile-up.
RECONCILE_LIMIT = 200

# A record that has failed this many times running is left alone. Without a ceiling, one
# permanently broken record - a mandatory master the target will never have - consumes the
# whole hourly budget forever and the genuinely stale records behind it never move.
MAX_RECONCILE_ATTEMPTS = 5


def _drifted(doctype, target, limit):
    """Records whose local version is newer than what KGGK last received.

    This single comparison is what the whole Sync State table exists for: `local_modified`
    is the source document's timestamp at the moment of the last successful push, so
    anything edited since sorts out here and nothing else does.

    Only records a plan still links (`plan_linked`) count - the same rule as a save. The limit
    is applied after that filter, not in the query: otherwise the oldest unlinked rows would
    fill every pass and the linked ones behind them would never be reached.
    """
    if limit <= 0:
        return []
    rows = frappe.db.sql(
        f"""
		select   state.record_name
		from     `tabKGGK Sync State` state
		join     `tab{doctype}` source on source.name = state.record_name
		where    state.record_doctype = %(doctype)s
		and      state.target_site = %(target)s
		and      (
		             (state.status = 'Synced' and (
		                 state.local_modified is null or source.modified > state.local_modified
		             ))
		             -- Pending is a push that was asked for and may never have been queued:
		             -- redis was down, the worker died, or the deduplicated job id was
		             -- refused because one was already running. It is the only record of
		             -- that intent, so it has to be visible here.
		             or (state.status in ('Pending', 'Partial')
		                 and state.attempts < %(max_attempts)s)
		             or (state.status = 'Failed' and state.attempts < %(max_attempts)s)
		         )
		order by source.modified asc
		""",
        {
            "doctype": doctype,
            "target": target,
            "max_attempts": MAX_RECONCILE_ATTEMPTS,
        },
        pluck=True,
    )
    linked = plan_linked(doctype, rows)
    return [name for name in rows or [] if name in linked][: cint(limit)]


def enqueue_reconcile_changes():
    """Cron entry point: a Cron frequency runs on the default queue, so hand the job to `long`."""
    frappe.enqueue(
        "gke_customization.gke_order_forms.doc_events.kggk_sync.reconcile_changes",
        queue="long",
        job_id="kggk_sync_reconcile_changes",
        deduplicate=True,
    )


def reconcile_changes():
    """Hourly: find what drifted out of step and push it. The safety net, not the main path.

    `item_on_update` already queues the ordinary case. This catches what it could not: a
    save made while KGGK was down, a job lost to a worker restart, a record edited by a
    patch or a bulk import that never fired the hook.

    Reads and enqueues only - no HTTP - so it finishes in milliseconds whatever the target
    is doing.
    """
    if in_reentrant_context():
        return

    # Before the switch, not after it: a stuck log is a stuck log whether or not anybody
    # wants drift reconciled, and leaving it Running is what makes it unrecoverable.
    try:
        reap_stale_runs()
    except Exception:
        frappe.logger("kggk_sync").exception("the stale-run sweep failed")

    if not cint(setting("auto_reconcile", 0)):
        return

    config, reason = get_sync_config()
    if not config:
        log_skip(reason, None, "hourly reconcile")
        return

    target = host_of(config.to_site)
    budget = cint(setting("reconcile_batch_size", 0)) or RECONCILE_LIMIT

    items = _drifted("Item", target, budget)
    boms = _drifted("BOM", target, budget - len(items))

    if not items and not boms:
        return

    frappe.logger("kggk_sync").info(
        f"{_stamp()} | RECONCILE     | - | - | {len(items)} item(s), {len(boms)} BOM(s) out of step"
    )
    enqueue_sync(
        items=items,
        boms=boms,
        trigger="Reconcile",
        reference=f"hourly {now_datetime():%Y-%m-%d %H:%M}",
        job_id="kggk_reconcile",
    )


# ============================================================================
# RETRY
# ============================================================================


# How long a run's log may go without progress before the supervisor looks at it. Looking is
# all this decides: a run is closed or re-sent only when the queue confirms no job is behind it.
STALE_SYNC_MINUTES = 30

# How many times a Queued run whose hand-off was lost is re-sent before it is closed instead.
MAX_REDISPATCH = 3

# A Pending Sync State row this old has missed its hand-off; see `_redispatch_pending`.
PENDING_GRACE_MINUTES = 10

# RQ states in which the job still exists and will run, or is running.
JOB_ALIVE = {"queued", "started", "deferred", "scheduled"}


def _job_state(job_id):
    """What the queue says about ``job_id``: an RQ status, ``"missing"``, or ``None`` if it could
    not be asked - in which case nothing may be concluded about the run."""
    if not job_id:
        return "missing"
    try:
        from frappe.utils.background_jobs import get_job_status

        status = get_job_status(job_id)
    except Exception:
        return None
    if status is None:
        return "missing"
    return str(getattr(status, "value", status)).lower()


def _heartbeat_age(log_name, heartbeat_on, modified):
    """Seconds since the worker last said it was alive."""
    try:
        beat = frappe.cache().get_value(f"kggk_hb::{log_name}", expires=True)
        if beat:
            return time.time() - float(beat)
    except Exception:
        pass
    return time_diff_in_seconds(now_datetime(), heartbeat_on or modified)


def reap_stale_runs():
    """Supervise runs that have gone quiet: leave the live ones, re-send the lost, close the dead.

    Scheduler-only, and deliberately not whitelisted: it bypasses permissions to rewrite logs
    that only a System Manager may write, so it must not be reachable as an RPC by any
    logged-in user.

    A quiet log used to be proof enough of a dead worker. It is not: a job can wait forty minutes
    in a busy long queue, or spend that long on one large upload, and declaring it dead let a
    retry run alongside the original. So the queue is asked about the job the log names:

    * still queued or running -> left alone; it is slow, not gone
    * gone, and the run never started -> its hand-off was lost: re-sent from the list written
      when it was queued, up to `MAX_REDISPATCH` times
    * gone after it started -> the worker died: closed, with what it still owes kept for Retry

    Either way the log's generation is bumped first, so a worker that was only paused cannot
    wake up and write over the run. If the queue cannot be asked at all, nothing is concluded.

    Deliberately not gated on "Hourly Change Check": a stuck run needs tidying whatever the
    settings say.
    """
    cutoff = add_to_date(now_datetime(), minutes=-STALE_SYNC_MINUTES)
    stale = frappe.get_all(
        LOG_DOCTYPE,
        filters={
            "status": ("in", [STATUS_QUEUED, STATUS_RUNNING]),
            "modified": ("<", cutoff),
        },
        fields=[
            "name",
            "status",
            "trigger",
            "reference",
            "job_id",
            "generation",
            "heartbeat_on",
            "modified",
        ],
        order_by="modified asc",
        limit=50,
    )

    closed, resent = [], []
    for row in stale:
        try:
            state = _job_state(row.job_id)
            if state is None:
                continue
            if state in JOB_ALIVE:
                continue
            if (
                not row.job_id
                and _heartbeat_age(row.name, row.heartbeat_on, row.modified)
                < STALE_SYNC_MINUTES * 60
            ):
                continue

            generation = cint(row.generation) + 1
            frappe.db.set_value(
                LOG_DOCTYPE, row.name, "generation", generation, update_modified=False
            )

            manifest = read_manifest(row.name)
            if (
                row.status == STATUS_QUEUED
                and manifest
                and row.trigger != "Prefill"
                and generation <= MAX_REDISPATCH + 1
                and _redispatch(row, manifest, generation)
            ):
                resent.append(row.name)
                continue

            reason = (
                "the queue has no job for this run any more - its worker stopped or the hand-off "
                "was lost"
                if row.status == STATUS_RUNNING
                else "it could not be handed to a worker"
            )
            summary = frappe.db.get_value(LOG_DOCTYPE, row.name, "summary") or ""
            frappe.db.set_value(
                LOG_DOCTYPE,
                row.name,
                {
                    "status": STATUS_FAILED,
                    "ended_on": now_datetime(),
                    "summary": f"{summary} | Stopped: {reason}. Retry Failed sends what it still "
                    "owes.".strip(" |"),
                },
            )
            if row.trigger == "Revise Field":
                # Its Sync State was written Pending at the save; nothing else will end it.
                _settle_revise_field_state(
                    row.reference, "Failed", f"Stopped: {reason}."
                )
            closed.append(row.name)
        except Exception:
            frappe.logger("kggk_sync").exception(f"could not supervise run {row.name}")

    if closed or resent:
        frappe.db.commit()
        frappe.logger("kggk_sync").info(
            f"{_stamp()} | SUPERVISED    | - | - | closed {len(closed)}, re-sent {len(resent)}: "
            + ", ".join(closed + resent)
        )

    try:
        _redispatch_pending()
    except Exception:
        frappe.logger("kggk_sync").exception("could not re-send pending records")
    return closed


def _redispatch(row, manifest, generation):
    """Send a Queued run again from the list written when it was queued."""
    config, reason = get_sync_config()
    if not config:
        return False
    job_id = f"{row.job_id or 'kggk_sync::' + row.name}::g{generation}"
    frappe.db.set_value(LOG_DOCTYPE, row.name, "job_id", job_id, update_modified=False)
    return _safe_enqueue(
        dict(
            method=SYNC_METHOD,
            queue="long",
            timeout=JOB_TIMEOUT,
            job_id=job_id,
            deduplicate=True,
            items=manifest.get("items") or [],
            boms=manifest.get("boms") or [],
            trigger=row.trigger,
            reference=row.reference,
            run_id=frappe.generate_hash(length=8),
            log_name=row.name,
            expect_target=host_of(config.to_site),
            expect_fingerprint=config.get("fingerprint"),
            copy_boms=manifest.get("copy_boms") or None,
            generation=generation,
        )
    )


def _redispatch_pending(limit=50):
    """Re-send single-record pushes whose hand-off never reached the queue.

    An Item or BOM save writes a Pending row and queues the push after commit. If redis was down
    at that moment, the row is the only trace - and the hourly check that would find it is
    optional. This is the dispatcher's job, not reconciliation, so it runs regardless: the same
    per-record job id as the save means a push that is merely waiting in the queue is not doubled.

    Only records a plan still links (`plan_linked`) are re-sent, filtered before the limit for
    the reason `_drifted` gives. A Pending row left by a save from before that rule existed is
    never sent.
    """
    config, reason = get_sync_config()
    if not config or not cint(setting("sync_updates", 1)):
        return []
    cutoff = add_to_date(now_datetime(), minutes=-PENDING_GRACE_MINUTES)
    pending = frappe.get_all(
        STATE_DOCTYPE,
        filters={
            "status": "Pending",
            "target_site": host_of(config.to_site),
            "modified": ("<", cutoff),
            "attempts": ("<", MAX_RECONCILE_ATTEMPTS),
        },
        fields=["record_doctype", "record_name"],
        order_by="modified asc",
    )
    linked = {
        doctype: plan_linked(
            doctype, [r.record_name for r in pending if r.record_doctype == doctype]
        )
        for doctype in MAPPED_DOCTYPES
    }
    rows = [r for r in pending if r.record_name in linked.get(r.record_doctype, ())][
        :limit
    ]
    sent = []
    for row in rows:
        key = "items" if row.record_doctype == "Item" else "boms"
        if _safe_enqueue(
            dict(
                method=SYNC_METHOD,
                queue="long",
                timeout=JOB_TIMEOUT,
                job_id=f"kggk_{row.record_doctype.lower()}::{row.record_name}",
                deduplicate=True,
                trigger=f"{row.record_doctype} Update",
                reference=row.record_name,
                run_id=frappe.generate_hash(length=8),
                expect_target=host_of(config.to_site),
                expect_fingerprint=config.get("fingerprint"),
                **{key: [row.record_name]},
            )
        ):
            sent.append(row.record_name)
    return sent


def owed_records(manifest, target):
    """Of what a run was asked to send, what is still not current on ``target``.

    Current means Synced at the version this site holds now. Partial, Failed, Pending, never
    attempted, or edited since: all owed. Two queries for the whole list, not two per record.
    """
    owed = {}
    for doctype, key in (("Item", "items"), ("BOM", "boms")):
        names = [n for n in dict.fromkeys(manifest.get(key) or []) if n]
        if not names:
            owed[doctype] = []
            continue
        states = {
            row.record_name: row
            for row in frappe.get_all(
                STATE_DOCTYPE,
                filters={
                    "record_doctype": doctype,
                    "record_name": ("in", names),
                    "target_site": target,
                },
                fields=["record_name", "status", "local_modified"],
            )
        }
        modified = {
            row.name: row.modified
            for row in frappe.get_all(
                doctype, filters={"name": ("in", names)}, fields=["name", "modified"]
            )
        }
        owed[doctype] = [
            n
            for n in names
            # Deleted here since: nothing left to send.
            if n in modified
            and not (
                n in states
                and states[n].status == "Synced"
                and states[n].local_modified
                and modified[n] <= states[n].local_modified
            )
        ]
    return owed["Item"], owed["BOM"]


@frappe.whitelist()
def retry_log(log_name):
    """Re-queue everything an earlier run still owes, into a new log.

    A new document rather than a rewrite of the old one: the failed attempt stays readable
    exactly as it was, which is the thing you go back to when the retry fails too.

    "Owes" is worked out from the list the run was given when it was queued - so records it never
    reached, a tail lost with a chunk, and Partial records all count - not from the rows it
    happened to write, which only describe what it got round to.
    """
    frappe.only_for("System Manager")

    log = frappe.get_doc(LOG_DOCTYPE, log_name)
    if log.status in (STATUS_QUEUED, STATUS_RUNNING):
        frappe.throw(_("This run is still {0}.").format(log.status))

    config, reason = get_sync_config()
    if not config:
        frappe.throw(_(reason), title=_("Sync Not Available"))

    # Partial is unfinished work too: the record is on the target and something it needs is not.
    unfinished = ("Failed", "Pending", "Partial")
    items = [
        r.record_name
        for r in log.records
        if r.status in unfinished and r.record_doctype == "Item"
    ]
    boms = [
        r.record_name
        for r in log.records
        if r.status in unfinished and r.record_doctype == "BOM"
    ]

    copy_boms = None
    manifest = read_manifest(log_name)
    if manifest:
        owed_items, owed_boms = owed_records(manifest, host_of(config.to_site))
        items = list(dict.fromkeys(items + owed_items))
        boms = list(dict.fromkeys(boms + owed_boms))
        copy_boms = manifest.get("copy_boms") or None
    elif log.trigger == "Manufacturing Plan" and log.reference:
        # A log written before runs recorded their list. The plan still has it: everything the
        # plan names that is not current, alongside whatever the rows say failed - the rows
        # alone miss the tail a lost chunk never reached.
        if frappe.db.exists("Manufacturing Plan", log.reference):
            plan_items, plan_boms, copy_boms = collect_plan_records(
                frappe.get_doc("Manufacturing Plan", log.reference)
            )
            owed_items, owed_boms = owed_records(
                {"items": plan_items, "boms": plan_boms}, host_of(config.to_site)
            )
            items = list(dict.fromkeys(items + owed_items))
            boms = list(dict.fromkeys(boms + owed_boms))

    if not items and not boms:
        frappe.throw(
            _("Nothing in this run is still owed, so there is nothing to retry.")
        )

    # What the old run owes is not proof a plan still wants it: the run may predate the plan
    # rule, or its plan may have been cancelled since. Refused here when none of it qualifies,
    # so the button says so at once; otherwise the worker skips what does not, row by row.
    permitted_items, permitted_boms, _skipped = plan_permitted(items, boms)
    if not permitted_items and not permitted_boms:
        frappe.throw(
            _(
                "None of the {0} record(s) this run still owes is linked by a submitted Manufacturing "
                "Plan on a Nova Glow subcontracting row, so nothing can be sent to KGGK."
            ).format(len(items) + len(boms)),
            title=_("Nothing Eligible to Retry"),
        )

    retry = frappe.get_doc(
        {
            "doctype": LOG_DOCTYPE,
            "trigger": "Retry",
            "reference": log_name,
            "target_site": config.to_site,
            "status": STATUS_QUEUED,
            "items_total": len(items),
            "boms_total": len(boms),
        }
    )
    retry.insert(ignore_permissions=True)

    enqueue_sync(
        items=items,
        boms=boms,
        trigger="Retry",
        reference=log_name,
        job_id=f"kggk_retry::{retry.name}",
        log_name=retry.name,
        copy_boms=copy_boms,
    )
    return retry.name


# ============================================================================
# PREFILL: MAKE THE TESTING SITE READY
# ============================================================================
#
# A testing site is usually a thinner copy of GK: it lacks custom fields that were added
# here later, and it lacks the item and BOM records the plans refer to. Pushing into it
# then fails in ways that look like sync bugs but are really "the target was never set up".
#
# This is the button on Data Migration in KGGK. It works in two presses on purpose: the
# first says what it would do, the second does it. The first press writes nothing, which
# matters because the second one creates Custom Fields on another site - and if the Testing
# Site field has been pointed somewhere unintended, a dry run is the last chance to notice.

# Doctypes reconciled by the button. Manufacturing Plan is checked so the target is ready
# for it, but plan documents themselves are never copied - only the items and BOMs they
# name.
PREFILL_DOCTYPES = ("Item", "BOM", "Manufacturing Plan")

# Custom Field properties worth carrying to the target. Deliberately not everything: `name`,
# `owner` and the timestamps are the target's to own, and `module` is skipped because the
# module that exists here may not exist there.
CUSTOM_FIELD_PROPERTIES = (
    "fieldname",
    "label",
    "fieldtype",
    "options",
    "insert_after",
    "description",
    "default",
    "depends_on",
    "mandatory_depends_on",
    "read_only_depends_on",
    "fetch_from",
    "fetch_if_empty",
    "precision",
    "length",
    "reqd",
    "read_only",
    "hidden",
    "unique",
    "no_copy",
    "allow_on_submit",
    "in_list_view",
    "in_standard_filter",
    "print_hide",
    "report_hide",
    "translatable",
    "non_negative",
    "permlevel",
)


def _local_custom_fields(doctype):
    """This site's Custom Fields for a doctype, keyed by fieldname."""
    rows = frappe.get_all(
        "Custom Field",
        filters={"dt": doctype},
        fields=list(CUSTOM_FIELD_PROPERTIES) + ["idx"],
        order_by="idx asc",
    )
    return {row["fieldname"]: row for row in rows if row.get("fieldname")}


def _plan_records(limit_plans=None):
    """Every item and BOM the submitted Manufacturing Plans' subcontracting rows name.

    Scoped to what the sync actually pushes. Copying all of `tabItem` would be tens of
    thousands of records on a live jewellery site and is not what this button is for.
    """
    plans = frappe.get_all(
        "Manufacturing Plan",
        filters={"docstatus": 1},
        pluck="name",
        order_by="modified desc",
        limit=limit_plans or None,
    )
    if not plans:
        return [], [], []

    # One query for every plan, not one query per plan. Child rows carry their parent's
    # docstatus, so submitted plans are selected without a join.
    filters = {
        "parenttype": "Manufacturing Plan",
        "subcontracting": 1,
        "docstatus": 1,
    }
    if limit_plans:
        filters["parent"] = ("in", plans)

    # The same columns the submit path reads, so a backfill sends the same dependency set as
    # the plan would have. Copy BOM above all: without it a historical plan's items asked for
    # a Copy BOM that this button never sent.
    fields = ["parent", "idx", "item_code", "manufacturing_bom", "subcontracting"]
    if _copy_bom_source_ready():
        fields.append(COPY_BOM_SOURCE[1])

    rows = frappe.get_all(
        "Manufacturing Plan Table",
        filters=filters,
        fields=fields,
        order_by="parent asc, idx asc",
    )

    items, boms, _copy_boms = _records_from_plan_rows(rows)
    return plans, items, boms


def _prefill_doctypes():
    """The doctypes the button reconciles, each with the table field that reaches it.

    Yields ``(doctype, parent_doctype, parent_fieldname)``; the parent pair is ``None`` for
    the three top-level doctypes. Child tables matter as much as their parents - a jewellery
    BOM's metal, diamond and finding rows carry their own custom fields, and one of those
    missing on the target rejects the whole BOM - but a child can only be judged in the light
    of its parent, which is what the pair is for. See `_field_gaps`.
    """
    out = []
    for parent in PREFILL_DOCTYPES:
        if not frappe.db.exists("DocType", parent):
            continue
        out.append((parent, None, None))
        for df in frappe.get_meta(parent).fields:
            if df.fieldtype in TABLE_TYPES and df.options:
                if not any(d == df.options for d, _p, _f in out):
                    out.append((df.options, parent, df.fieldname))
    return out


def _prefill_doctype_names():
    return [d for d, _p, _f in _prefill_doctypes()]


# Doctypes whose records this engine actually sends. Manufacturing Plan is examined so the
# target is understood, but plan documents are never copied - only the items and BOMs their
# subcontracting rows name - so a gap on a plan doctype is a note, not an obstacle.
PUSHED_DOCTYPES = set(MAPPED_DOCTYPES)


def _field_gaps(config, run=None):
    """What the target is missing, per doctype.

    Splits deliberately. A missing *custom* field is ours to create. A missing *standard*
    field means the two sites are running different app versions, and papering over that
    with a same-named Custom Field would hide a real problem behind a field that only looks
    right - so those are reported and never created.
    """
    creatable = []
    standard_gaps = []
    informational_gaps = []
    unreadable = []
    expected_absent = []
    seen_fields = {}

    for doctype, parent, parent_field in _prefill_doctypes():
        # A child table the target does not have a field for is not a hole in the check - the
        # target simply does not carry that table, the parent gap already says so, and its
        # rows are never sent. `BOM Scrap Item` on a target whose BOM has no `scrap_items` is
        # the case: calling that "unreadable" made every check incomplete, for ever, over a
        # table nothing was going to push.
        if (
            parent
            and seen_fields.get(parent) is not None
            and parent_field not in seen_fields[parent]
        ):
            expected_absent.append(
                f"{doctype} (the target's {parent} has no {parent_field})"
            )
            continue

        target_fields = get_target_fields(config, doctype, run=run)
        if target_fields is None:
            unreadable.append(doctype)
            continue
        seen_fields[doctype] = target_fields

        # Whether a gap here can stop anything depends on whether we ever send this doctype.
        root = parent or doctype
        bucket = standard_gaps if root in PUSHED_DOCTYPES else informational_gaps

        local_custom = _local_custom_fields(doctype)
        for df in frappe.get_meta(doctype).fields:
            name = df.fieldname
            if not name or name in target_fields or df.fieldtype in LAYOUT_TYPES:
                continue
            if name in local_custom:
                row = dict(local_custom[name])
                row.pop("idx", None)
                row["dt"] = doctype
                creatable.append(row)
            else:
                bucket.append(f"{doctype}.{name} ({df.fieldtype})")

    # Data the target should carry that this site has no field for, so the gap logic above -
    # which works by comparing the two schemas - cannot see it either. Ordinary fields, unlike
    # the identity ones below: deselecting one only means the target goes without it.
    for doctype, fields in TARGET_ONLY_FIELDS.items():
        target_fields = seen_fields.get(doctype)
        if target_fields is None:
            continue
        for field in fields:
            if field["fieldname"] not in target_fields:
                row = dict(field)
                row["dt"] = doctype
                creatable.append(row)

    # The three fields that let a record be found by where it came from. They exist only on
    # the target - there is nothing to mirror them from here - so the gap logic above cannot
    # see them, and without them every push falls back to matching on name.
    for doctype in MAPPED_DOCTYPES:
        target_fields = seen_fields.get(doctype)
        if target_fields is None:
            continue
        for field in IDENTITY_FIELDS:
            if field["fieldname"] not in target_fields:
                row = dict(field)
                row["dt"] = doctype
                # Not a decoration. Deselecting one of these leaves the upsert with nothing to
                # match on, and `_send` then refuses the record rather than guessing at its
                # name - so the form has to be able to say so before the choice is made.
                row["is_identity"] = 1
                creatable.append(row)

    return creatable, standard_gaps, informational_gaps, unreadable, expected_absent


def _create_custom_field(config, row):
    """POST one Custom Field to the target. Returns ``(ok, message)``."""
    # `is_identity` is a marker for the selection dialog, not a Custom Field property. It was
    # being POSTed to the target as a junk key.
    payload = {
        k: v for k, v in row.items() if v not in (None, "") and k != "is_identity"
    }
    payload["dt"] = row["dt"]

    response = api_post(config, "/api/resource/Custom Field", json=payload)
    if response.ok:
        return True, "created"

    # `insert_after` names a field that may not exist on the target - the field itself is
    # still worth creating, it just lands at the end of the form instead.
    if payload.pop("insert_after", None):
        retry = api_post(config, "/api/resource/Custom Field", json=payload)
        if retry.ok:
            return True, "created without insert_after"
        return False, retry.message()

    return False, response.message()


# A run older than this that still says Running is almost certainly a worker that died, not
# a run still going. It stops one stuck run from blocking the button forever.
STALE_RUN_MINUTES = 120


def _prefill_in_flight():
    """The name of a prefill that is genuinely still running, if there is one."""
    for row in frappe.get_all(
        LOG_DOCTYPE,
        filters={
            "trigger": "Prefill",
            "status": ("in", [STATUS_QUEUED, STATUS_RUNNING]),
        },
        fields=["name", "modified"],
        order_by="modified desc",
        limit=5,
    ):
        age = time_diff_in_seconds(now_datetime(), row.modified)
        if age < STALE_RUN_MINUTES * 60:
            return row.name
    return None


def _stored_result(log_name):
    """The findings a prefill check wrote onto its log, or ``None``."""
    if not log_name:
        return None
    stored = frappe.db.get_value(LOG_DOCTYPE, log_name, "check_result")
    if stored:
        try:
            return frappe.parse_json(stored)
        except Exception:
            return None

    # A log written before the result had a field of its own kept it at the end of `problems`.
    problems = frappe.db.get_value(LOG_DOCTYPE, log_name, "problems") or ""
    start = problems.rfind("{")
    if start == -1:
        return None
    try:
        return frappe.parse_json(problems[start:])
    except Exception:
        return None


# The three things the buttons do, in increasing order of consequence. `all` is what the
# old two-press Apply did, kept so an existing client keeps working.
ACTION_CHECK = "check"  # reads the target, writes nothing
ACTION_FIELDS = "fields"  # creates the missing Custom Fields on the target
ACTION_RECORDS = "records"  # queues the missing Items and BOMs
ACTION_ALL = "all"
ACTIONS = (ACTION_CHECK, ACTION_FIELDS, ACTION_RECORDS, ACTION_ALL)


def _blocks_record_push(result):
    """Why the missing records must not be queued from this check, or ``None``.

    Deliberately narrower than it used to be. The first version refused on any version gap,
    and on a real pair of sites there are always version gaps - they are a permanent fact
    about two different deployments, not a transient fault - so the check closed
    `Partially Completed` every time and the button could never be pressed. That is a worse
    failure than the one it was guarding against.

    What genuinely stops a push is not knowing *which* records are missing. Everything else
    degrades a push without invalidating it: a field the target lacks is dropped and
    reported, which is exactly what the report exists to say.
    """
    if not result:
        return _(
            "The check did not record its findings, so there is nothing to act on."
        )
    if cint(result.get("unchecked")):
        return _(
            "{0} record(s) could not be checked against the target, so this run does not know "
            "what is missing. Run the check again."
        ).format(cint(result.get("unchecked")))

    # Item and BOM are the two doctypes whose records are actually sent. Not being able to
    # read their schema means every field would be sent blind, and the check cannot say what
    # is missing - which is the one question the push depends on.
    blind = [d for d in (result.get("schema_unreadable") or []) if d in PUSHED_DOCTYPES]
    if blind:
        return _("The target's field list could not be read for {0}.").format(
            ", ".join(blind)
        )
    return None


def _prefill_warnings(result):
    """Things worth saying out loud that are nonetheless not reasons to stop."""
    notes = []
    gaps = result.get("standard_field_gaps") or []
    if gaps:
        notes.append(
            _(
                "{0} standard field(s) are absent on the target, so the two sites are on "
                "different app versions. Those fields cannot be created here - they are "
                "dropped from each record and listed in the run's problems."
            ).format(len(gaps))
        )
    soft = [
        d for d in (result.get("schema_unreadable") or []) if d not in PUSHED_DOCTYPES
    ]
    if soft:
        notes.append(
            _(
                "The field list could not be read for {0}; every field of those will be sent "
                "and the target left to decide."
            ).format(", ".join(soft))
        )
    if result.get("informational_gaps"):
        notes.append(
            _(
                "{0} gap(s) are on Manufacturing Plan, whose documents are never copied - only "
                "the items and BOMs its rows name. They do not affect the sync."
            ).format(len(result["informational_gaps"]))
        )
    return notes


@frappe.whitelist()
def start_prefill(
    action=ACTION_CHECK, limit_plans=None, check_log=None, fields=None, apply=None
):
    """Hand one of the prefill actions to a worker and return the log to watch.

    Three separate presses rather than one that does everything, because they are three
    different decisions: reading the target, changing its schema, and sending it ten
    thousand records. Rolling them together meant nobody could create the missing fields
    without also committing to the push.

    Answers in milliseconds. Only refusals happen here - a configuration problem or an
    unreachable target should be a sentence on screen, not a log entry you have to find.
    """
    frappe.only_for("System Manager")

    # `apply=1` was the old "do everything" press.
    if apply is not None and cint(apply):
        action = ACTION_ALL
    if action not in ACTIONS:
        frappe.throw(_("Unknown action {0}.").format(action))

    # The form sends the chosen fields as JSON, and `bench execute` sends a real list.
    if isinstance(fields, str):
        try:
            fields = frappe.parse_json(fields)
        except Exception:
            frappe.throw(_("Could not read the list of fields to create."))
    if fields is not None and not isinstance(fields, (list, tuple)):
        frappe.throw(_("The list of fields to create must be a list."))

    config, reason = get_sync_config()
    if not config:
        frappe.throw(_(reason), title=_("KGGK Sync Not Available"))

    # One short call, no retries. Eight seconds to learn the target is unreachable beats two
    # minutes of gateway timeout followed by a guess.
    reachable, message = check_connectivity(config)
    if not reachable:
        frappe.throw(message, title=_("Cannot Reach the Target Site"))

    # Said here, where somebody just pressed a button, rather than in a log they have to go
    # and find.
    company_ok, company_message = verify_target_company(config)
    if not company_ok:
        frappe.throw(company_message, title=_("Target Company Not Found"))

    # Queueing records acts on a list somebody read and approved, so it has to be the list
    # from a specific check against this same target. Creating fields does not: it works out
    # what is missing there and then, so there is no stale answer to act on - which is what
    # lets it be a single press.
    if action in (ACTION_RECORDS, ACTION_ALL) and not check_log:
        frappe.throw(
            _("Run the check first, then push its result."), title=_("Nothing to Push")
        )

    if check_log:
        log = frappe.db.get_value(
            LOG_DOCTYPE, check_log, ["trigger", "status", "target_site"], as_dict=True
        )
        if not log or log.trigger != "Prefill":
            frappe.throw(_("{0} is not a prefill check.").format(check_log))
        if log.status in (STATUS_QUEUED, STATUS_RUNNING):
            # Its findings are still being written; the counts on it are not final yet.
            frappe.throw(
                _("That run is still {0}.").format(log.status), title=_("Not Finished")
            )
        if host_of(log.target_site) != host_of(config.to_site):
            frappe.throw(
                _("That check was run against {0}, but To Site is now {1}.").format(
                    host_of(log.target_site), host_of(config.to_site)
                ),
                title=_("Target Changed"),
            )

    if action in (ACTION_RECORDS, ACTION_ALL):
        # The push acts on exactly what that check approved, against the settings it was run
        # with. The worker checks those records again before sending any of them.
        approved = _stored_result(check_log)
        refusal = _approval_refusal(approved, config) or _blocks_record_push(approved)
        if refusal:
            frappe.throw(refusal, title=_("Check Not Usable"))

    running = _prefill_in_flight()
    if running:
        frappe.throw(
            _("A prefill is already running: {0}").format(running),
            title=_("Already Running"),
        )

    labels = {
        ACTION_CHECK: _("Check only"),
        ACTION_FIELDS: _("Create missing fields"),
        ACTION_RECORDS: _("Push missing records"),
        ACTION_ALL: _("Create fields and push records"),
    }
    log = frappe.get_doc(
        {
            "doctype": LOG_DOCTYPE,
            "trigger": "Prefill",
            "reference": labels[action],
            "target_site": config.to_site,
            "status": STATUS_QUEUED,
            "generation": 1,
        }
    )
    log.insert(ignore_permissions=True)
    job_id = f"kggk_prefill::{log.name}"
    log.db_set("job_id", job_id, update_modified=False)

    _dispatch(
        method="gke_customization.gke_order_forms.doc_events.kggk_sync.run_prefill",
        queue="long",
        timeout=JOB_TIMEOUT,
        job_id=job_id,
        deduplicate=True,
        log_name=log.name,
        action=action,
        fields=fields,
        limit_plans=limit_plans,
        check_log=check_log,
        expect_target=host_of(config.to_site),
        expect_fingerprint=config.get("fingerprint"),
    )

    return {
        "log": log.name,
        "target": config.to_site,
        "connection": message,
        "action": action,
    }


def _identity_ready(config, doctype, run=None):
    """Can the target be asked "which record came from ours?" for this doctype.

    ``True`` when it has all three identity fields, ``False`` when it has none of them yet (so
    nothing there can claim to come from us), ``None`` when its schema could not be read.
    """
    fields = get_target_fields(config, doctype, run=run)
    if fields is None:
        return None
    return all(f["fieldname"] in fields for f in IDENTITY_FIELDS)


def _presence(config, doctype, names, run, identity_ready):
    """Is each of our records on the target - this record, not merely its name?

    Returns ``(present, unknown, collisions)``:

    * ``present``    ``{name: bool}`` for every name that could be answered
    * ``unknown``    names that could not be checked; never assumed present
    * ``collisions`` names the target does not hold by identity while it does have a record of
      the same name - somebody else's record, or one pushed before identities existed. Reported,
      never counted as present: that is how a push of `BOM-RING-001` used to be skipped because
      KGGK's own, unrelated `BOM-RING-001` answered for it.

    A recorded mapping is checked by the target's name for the record; anything else is looked
    up by identity, in batches.
    """
    target_host = host_of(config.to_site)
    present, unknown, collisions = {}, [], []

    recorded = recorded_target_names(doctype, names, target_host)
    if recorded:
        exists = api_exists_many(
            config, doctype, sorted(set(recorded.values())), run=run
        )
        for name, target_name in recorded.items():
            if target_name not in exists:
                unknown.append(name)
            elif exists[target_name]:
                present[name] = True
            # Recorded but gone from the target: asked about by identity below.

    rest = [n for n in names if n not in present and n not in unknown]
    if not rest:
        return present, unknown, collisions

    if identity_ready is None:
        return present, unknown + rest, collisions

    if identity_ready:
        found, asked = api_identity_many(config, doctype, rest, run=run)
    else:
        # The target has no identity fields at all, so nothing over there came from us.
        found, asked = {}, set(rest)

    for name in rest:
        if name in found:
            present[name] = True
        elif name in asked:
            present[name] = False
        else:
            unknown.append(name)

    not_found = [n for n in rest if present.get(n) is False]
    if not_found:
        same_named = api_exists_many(config, doctype, not_found)
        collisions = [n for n in not_found if same_named.get(n)]
    return present, unknown, collisions


# How many names a result keeps for display. The approved lists themselves are never trimmed.
MAX_LISTED = 200


def _assess(config, items, boms, run, scope=None):
    """What of ``items`` and ``boms`` the target is missing, by identity."""
    scope = scope or {}
    out = {
        "scope": scope,
        "plans_scanned": scope.get("plans") or 0,
        "items_total": len(items),
        "boms_total": len(boms),
    }
    missing, unknown_all, collisions = {}, [], []
    for doctype, names in (("Item", items), ("BOM", boms)):
        present, unknown, same_named = _presence(
            config, doctype, names, run, _identity_ready(config, doctype, run=run)
        )
        missing[doctype] = [n for n in names if present.get(n) is False]
        unknown_all += [f"{doctype} {n}" for n in unknown]
        collisions += [f"{doctype} {n}" for n in same_named]

    out.update(
        {
            "missing_items": missing["Item"],
            "missing_boms": missing["BOM"],
            "items_missing": len(missing["Item"]),
            "boms_missing": len(missing["BOM"]),
            "unchecked": len(unknown_all),
            "unchecked_records": unknown_all[:MAX_LISTED],
            "name_collisions": collisions[:MAX_LISTED],
        }
    )
    if collisions:
        run.mismatch(
            None,
            None,
            f"{len(collisions)} record(s) are not on the target, though a record of the same "
            "name is - a different record, or one pushed before source identities existed. They "
            "count as missing and will be sent: " + ", ".join(collisions[:10]),
            kind="NAME-COLLISION",
        )
    return out


# What a check hands to the action that acts on it. Everything else in a result is recomputed.
APPROVED_KEYS = (
    "scope",
    "plans_scanned",
    "items_total",
    "boms_total",
    "missing_items",
    "missing_boms",
    "items_missing",
    "boms_missing",
    "unchecked",
    "unchecked_records",
    "name_collisions",
)


def _approval_refusal(approved, config):
    """Why ``approved`` cannot be acted on against ``config``, or ``None``."""
    if not approved:
        return _(
            "The check did not record its findings, so there is nothing to act on."
        )
    if "missing_items" not in approved or "missing_boms" not in approved:
        return _(
            "That check was run by an older version and did not record which records it "
            "approved. Run the check again."
        )
    if host_of(approved.get("target")) != host_of(config.to_site):
        return _("That check was run against {0}, but To Site is now {1}.").format(
            host_of(approved.get("target")), host_of(config.to_site)
        )
    if approved.get("fingerprint") and approved["fingerprint"] != config.get(
        "fingerprint"
    ):
        return _("The KGGK settings changed after that check was run. Run it again.")
    return None


def _revalidate(config, approved, run):
    """Check exactly the approved records again. Never adds one.

    A record approved as missing that has since arrived is dropped; one that no longer exists
    here is dropped and said; one that cannot be checked now makes the set unusable.
    """
    wanted_items = list(approved.get("missing_items") or [])
    wanted_boms = list(approved.get("missing_boms") or [])
    items = [n for n in wanted_items if frappe.db.exists("Item", n)]
    boms = [n for n in wanted_boms if frappe.db.exists("BOM", n)]
    gone = (len(wanted_items) - len(items)) + (len(wanted_boms) - len(boms))
    if gone:
        run.line(
            "INFO",
            None,
            None,
            f"{gone} approved record(s) no longer exist here, skipped",
        )

    out = _assess(config, items, boms, run, scope=approved.get("scope") or {})
    out["approved_items"] = len(wanted_items)
    out["approved_boms"] = len(wanted_boms)
    return out


def run_prefill(
    log_name,
    action=ACTION_CHECK,
    limit_plans=None,
    expect_target=None,
    expect_fingerprint=None,
    fields=None,
    apply=None,
    check_log=None,
):
    """Work out what the target is missing and, depending on the action, fill it in.

    A record push acts on the set a check approved - ``check_log`` - and nothing else. It is
    checked again, never widened: plans submitted since the check wait for the next one, and a
    fresh check that cannot complete stops the push instead of being a footnote to it.

    Never throws for a *sync* problem. A target that rejects one field is reported and the
    rest continues; the log says what happened either way.
    """
    if apply is not None and cint(apply):
        action = ACTION_ALL
    if action not in ACTIONS:
        action = ACTION_CHECK

    config, reason = get_sync_config()
    if not config:
        _close_prefill(log_name, STATUS_FAILED, reason)
        return

    blocked = _wrong_target(config, expect_target, expect_fingerprint)
    if blocked:
        _close_prefill(log_name, STATUS_FAILED, blocked)
        return

    run = SyncRun(
        trigger="Prefill",
        reference=config.to_site,
        config=config,
        log_name=log_name,
    )
    run.flush(STATUS_RUNNING)

    (
        creatable,
        standard_gaps,
        informational_gaps,
        unreadable,
        expected_absent,
    ) = _field_gaps(config, run=run)
    for line in standard_gaps:
        run.mismatch(
            None, None, f"standard field absent on target: {line}", kind="VERSION-GAP"
        )

    result = {
        "action": action,
        "applied": action != ACTION_CHECK,
        "target": config.to_site,
        # What the approval is bound to. A push refuses if the settings no longer match.
        "fingerprint": config.get("fingerprint"),
        "fields_to_create": [f"{r['dt']}.{r['fieldname']}" for r in creatable],
        # Which of those the matching depends on, so the form can mark them and warn if they
        # are unticked rather than letting the push fail later for a reason nobody connects
        # back to a checkbox.
        "identity_fields": [
            f"{r['dt']}.{r['fieldname']}" for r in creatable if r.get("is_identity")
        ],
        "standard_field_gaps": standard_gaps,
        "informational_gaps": informational_gaps,
        "schema_unreadable": unreadable,
        "expected_absent": expected_absent,
    }

    approved = _stored_result(check_log) if check_log else None
    if action in (ACTION_RECORDS, ACTION_ALL):
        refusal = _approval_refusal(approved, config)
        if refusal:
            run.problem("BLOCKED", None, None, refusal)
            _close_prefill(
                log_name, STATUS_FAILED, refusal, result=result, run=run, report=False
            )
            return result
        result.update(_revalidate(config, approved, run))
    elif approved is not None and not _approval_refusal(approved, config):
        # Creating fields from a check: carry its approved set forward, so this run's log can
        # offer the push for the same records the operator already read.
        result.update(
            {key: approved.get(key) for key in APPROVED_KEYS if key in approved}
        )
    else:
        plans, items, boms = _plan_records(limit_plans)
        result.update(
            _assess(
                config,
                items,
                boms,
                run,
                scope={"limit_plans": limit_plans, "plans": len(plans)},
            )
        )

    run.items_total = result.get("items_total") or 0
    run.boms_total = result.get("boms_total") or 0
    result["blocked_reason"] = _blocks_record_push(result)
    result["warnings"] = _prefill_warnings(result)

    if action == ACTION_CHECK:
        result["message"] = _(
            "Checked {0}. {1} field(s) would be created, {2} item(s) and {3} BOM(s) would be pushed."
        ).format(
            config.to_site,
            len(creatable),
            result["items_missing"],
            result["boms_missing"],
        )
        # Only a check that could not answer its own question is incomplete. Version gaps are
        # a finding, not a fault - they are the answer, not a failure to produce one.
        incomplete = bool(result["unchecked"]) or bool(unreadable)
        if incomplete:
            result["message"] += _(
                " Incomplete: {0} record(s) could not be checked, {1} doctype(s) unreadable."
            ).format(result["unchecked"], len(unreadable))
        # `report=False`: a check reads the target and writes nothing to it. Its findings live
        # in this site's log, which is where the operator who pressed the button looks.
        _close_prefill(
            log_name,
            STATUS_PARTIAL if incomplete else STATUS_COMPLETED,
            result["message"],
            result=result,
            run=run,
            report=False,
        )
        return result

    if action in (ACTION_RECORDS, ACTION_ALL) and result["blocked_reason"]:
        # The approved set could not be checked again just now. Pushing it anyway would act on
        # an answer this run cannot vouch for.
        message = _("Nothing was pushed: {0}").format(result["blocked_reason"])
        run.problem("BLOCKED", None, None, message)
        _close_prefill(
            log_name, STATUS_FAILED, message, result=result, run=run, report=False
        )
        return result

    created, failed, skipped = [], [], []
    if action in (ACTION_FIELDS, ACTION_ALL):
        # `fields` is what the operator ticked. None means "everything you found", which is
        # what a caller with no form - `bench execute`, the deprecated entry point - means.
        wanted = None if fields is None else {str(f) for f in fields}
        for row in creatable:
            label = f"{row['dt']}.{row['fieldname']}"
            if wanted is not None and label not in wanted:
                skipped.append(label)
                run.line("FIELD-SKIPPED", row["dt"], row["fieldname"], "not selected")
                continue
            ok, message = _create_custom_field(config, row)
            if ok:
                created.append(label)
                run.line("FIELD-CREATED", row["dt"], row["fieldname"], message)
            else:
                failed.append(label)
                run.mismatch(
                    row["dt"],
                    row["fieldname"],
                    f"could not create on target - {message}",
                    kind="FIELD-CREATE-FAILED",
                )

        # Leaving one of these out is allowed - it is the operator's call - but it has a
        # consequence they will otherwise meet much later, as records refusing to send.
        left_out = [
            f
            for f in (result.get("identity_fields") or [])
            if f in skipped or f in failed
        ]
        if left_out:
            run.mismatch(
                None,
                None,
                "the source-identity field(s) "
                + ", ".join(left_out)
                + " were not created, so "
                "records of those doctypes cannot be matched on the target and will be refused "
                "rather than guessed at",
                kind="IDENTITY-UNAVAILABLE",
            )

        if created:
            # Records held Partial for a field the target did not have can go across now.
            _reset_partial_attempts(host_of(config.to_site))

        # The target's schema is now different, so anything cached about it is stale.
        for doctype in _prefill_doctype_names():
            frappe.cache().delete_value(
                f"kggk_target_fields::{host_of(config.to_site)}::{doctype}"
            )
            frappe.cache().delete_value(_submit_fields_key(config, doctype))
            frappe.cache().delete_value(_identity_key(config, doctype))

    queued = False
    if action in (ACTION_RECORDS, ACTION_ALL):
        queued = enqueue_sync(
            items=result["missing_items"],
            boms=result["missing_boms"],
            trigger="Prefill",
            reference=f"prefill {log_name}",
        )

    parts = []
    if action in (ACTION_FIELDS, ACTION_ALL):
        parts.append(
            _("{0} field(s) created, {1} failed, {2} not selected.").format(
                len(created), len(failed), len(skipped)
            )
        )
    if action in (ACTION_RECORDS, ACTION_ALL):
        parts.append(
            _("{0} item(s) and {1} BOM(s) queued for push.").format(
                result["items_missing"], result["boms_missing"]
            )
        )
    result.update(
        {
            "fields_created": created,
            "fields_failed": failed,
            "fields_skipped": skipped,
            "records_queued": bool(queued),
            "message": " ".join(parts),
        }
    )
    # What is still outstanding after this run, so the same log can offer to finish the job
    # rather than sending the operator back to run another check.
    result["fields_to_create"] = sorted(set(failed) | set(skipped))
    # Skipped counts as unfinished, not as success. A run where every field was left unticked
    # created nothing at all, and reporting that as "Completed" is how a missing field on the
    # target ends up looking like a sync bug instead of a field that was never asked for.
    _close_prefill(
        log_name,
        STATUS_PARTIAL if (failed or skipped) else STATUS_COMPLETED,
        result["message"],
        result=result,
        run=run,
    )
    return result


def _reset_partial_attempts(target):
    """Give every Partial record on ``target`` its reconciler retries back.

    A record waiting on a field the target lacked has usually spent its five hourly attempts by
    the time someone creates the field; without this it would never be looked at again.
    """
    try:
        frappe.db.set_value(
            STATE_DOCTYPE,
            {"target_site": target, "status": "Partial"},
            "attempts",
            0,
            update_modified=False,
        )
    except Exception:
        frappe.logger("kggk_sync").exception("could not reset Partial attempts")


def _close_prefill(log_name, status, message, result=None, run=None, report=True):
    """Write the prefill's answer onto its log. The only place the button's result lives.

    ``report`` sends the problem lines to the target's Error Log as well. Only for actions that
    write to the target anyway - a check is read-only, and posting a report from it broke that
    promise (and needed a permission the checking account may not have).
    """
    if run:
        # Flush first. `report` sends the problem lines to the *target's* Error Log, and
        # `flush` is the only thing that writes them here - so without this, the reason a
        # field could not be created was readable on KGGK and nowhere on the site whose
        # operator pressed the button. `run_prefill` flushes before it creates anything, so
        # every FIELD-CREATE-FAILED line was raised after the last flush.
        run.flush()
        if report:
            run.report(status)
    try:
        doc = frappe.get_doc(LOG_DOCTYPE, log_name)
        doc.status = status
        doc.summary = message
        doc.ended_on = now_datetime()
        doc.progress = 100.0
        if result:
            doc.items_total = result.get("items_total") or 0
            doc.boms_total = result.get("boms_total") or 0
            # The check's findings, for the button that acts on them. A field of its own: the
            # approved lists can be thousands of names, and `problems` is trimmed from the
            # front, which used to cut the opening brace off the JSON and lose the result.
            doc.check_result = frappe.as_json(result, indent=1)
        if run and run.rows:
            for row in run.rows:
                doc.append("records", row)
            run.rows = []
        doc.flags.ignore_version = True
        doc.save(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        frappe.logger("kggk_sync").exception(f"could not close prefill log {log_name}")


@frappe.whitelist()
def prefill_result(log_name):
    """The stored findings of a prefill check, for the form that offers to act on them."""
    frappe.only_for("System Manager")
    result = _stored_result(log_name)
    if result:
        # Recomputed rather than trusted from the stored copy: the form must be told what the
        # server will actually enforce right now, and both go through the same function so
        # they cannot disagree and leave a button that throws when pressed.
        result["blocked_reason"] = _blocks_record_push(result)
        result["warnings"] = _prefill_warnings(result)
    return result


@frappe.whitelist()
def prefill_testing_site(apply=0, limit_plans=None):
    """Deprecated. Kept so an older client calling the previous name still works."""
    return start_prefill(apply=apply, limit_plans=limit_plans)
