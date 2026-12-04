"""The what's-next email (unit flows-calendar, bead beads-g1sx): `concert-mcp upcoming`, run by `/upcoming`.

Every upcoming show from the records, mailed to the owner: the gws account's own address, the one that sends.
Never raises: a refusal from Gmail is the provider's reply.
"""

from __future__ import annotations

from concert_mcp.flows.records import all_records
from concert_mcp.flows.services import Services
from concert_mcp.result import FixInput, Kind, NeedUser, Outcome, ProviderError, crash_outcome, outcome_from
from concert_mcp.text.upcoming import render_upcoming_html, render_upcoming_subject, upcoming

GMAIL_NOT_SET_UP = "{operator}: Gmail is not set up on the host."
# gws's own refusal reply names Google Calendar; a mail refusal says what was refused and the scope it needs.
GMAIL_REFUSED = (
    "Gmail refused the what's-next email. {operator}: check `gws auth login -s calendar,tasks,gmail` on the host."
)


def upcoming_outcome(svc: Services, *, dry_run: bool = False) -> Outcome:
    """Render the upcoming shows and mail them; a dry run shows the mail and sends nothing."""
    try:
        records = [r for _path, r in all_records(svc.state, svc.settings.concerts_dir)]
        shows = upcoming(records, now=svc.clock.now())
        subject, html = render_upcoming_subject(shows), render_upcoming_html(shows)
        if svc.gmail is None:
            return Outcome(Kind.ERROR, reply=GMAIL_NOT_SET_UP.format(operator=svc.operator), error="no Gmail")
        to = svc.gmail.profile_address()
        data = {"to": to, "subject": subject, "count": len(shows)}
        if dry_run or svc.settings.dry_run:
            reply = f"**Would mail {to}**: {subject}\n{html}"
            return Outcome(Kind.DRY_RUN, reply=reply, data={**data, "html": html})
        message_id = svc.gmail.send(to=to, subject=subject, html=html)
        n = len(shows)
        reply = f"Sent: {n} upcoming show{'' if n == 1 else 's'} to {to}"
        return Outcome(Kind.OK, reply=reply, data={**data, "message_id": message_id})
    except ProviderError as e:
        reply = GMAIL_REFUSED.format(operator=svc.operator)
        return Outcome(Kind.ERROR, reply=reply, error=str(e.error)[:300], data={"provider": e.provider})
    except (FixInput, NeedUser) as e:
        return outcome_from(e)
    except Exception as e:  # noqa: BLE001 - a command never raises
        return crash_outcome(e, svc.operator)
