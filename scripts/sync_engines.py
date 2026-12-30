"""
Copy the OI Lab engines from the sibling QuantFlux repo into bravo.

    python scripts/sync_engines.py           rewrite bravo's copies
    python scripts/sync_engines.py --check   report files that differ, change nothing

QuantFlux is only ever read. IMPORTS maps its modules onto bravo's; EDITS lists every
other difference, so together they are the complete list of what is not identical.
Bravo's live-exit fixes are in engine_fixes.py. Change a trading rule in QuantFlux, then run this. Never edit the copies by hand.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine_fixes import CUT, ORB, SCALPER  # noqa: E402

BRAVO = Path(__file__).resolve().parent.parent
QUANTFLUX = BRAVO.parent / "quantflux"

FILES = {
    "research/oi_lab/indices.py": "app/engines/indices.py",
    **{f"research/oi_autotrade/{f}.py": f"app/engines/oi_autotrade/{f}.py" for f in ("config", "contracts", "engine")},
    **{f"research/scalper/{f}.py": f"app/engines/scalper/{f}.py"
       for f in ("config", "engine", "models", "premium", "signals")},
    **{f"research/gap_score_orb/{f}.py": f"app/engines/gap_score_orb/{f}.py" for f in ("config", "engine", "models")},
    "app/routes/oi_autotrade_routes.py": "app/routes/oi_autotrade_routes.py",
    "app/routes/scalper_routes.py": "app/routes/scalper_routes.py",
    "app/routes/gap_score_orb_routes.py": "app/routes/gap_score_orb_routes.py",
}

IMPORTS = [
    ("from research.market_store import store as MS", "from app.engines import market_store as MS"),
    ("from research.oi_lab import", "from app.engines import"),
    ("from research.", "from app.engines."),
    ("from core.logger import", "from app.engines.host import"),
    ("from core.risk_fence import", "from app.engines.host import"),
    ("from core import notify as _NOTIFY", "from app.engines import host as _NOTIFY"),
    ("from core.models import", "from app.db.models import"),
    ("from core.database import", "from app.db import"),
    ("from core.broker import", "from app.broker import"),
    ("from core.auth import login_required", "from app.auth import require_user as login_required"),
    ("from core.auth import UserZerodhaAuth", "from app import zerodha_auth as UserZerodhaAuth"),
    ("from config import settings", "from app import config as settings"),
]

_JSONB = '''try:
    from sqlalchemy.dialects.postgresql import JSONB
except Exception:  # pragma: no cover
    from sqlalchemy import JSON as JSONB  # type: ignore
'''
_KILL_MODEL = '''class KillReq(BaseModel):
    on: bool = False
    reason: str = ""


'''
_KILL_ROUTE = '''@router.post("/kill")
@safe("kill-switch")
def kill(req: KillReq, db: Session = Depends(get_db),
         user_id: int = Depends(login_required)):
    saved = CFG.save(db, user_id,
                     {"kill_switch": bool(req.on),
                      "kill_reason": req.reason or ""})
    return {"status": "ok", "kill_switch": saved["kill_switch"],
            "kill_reason": saved["kill_reason"]}


'''
_BACKTEST_CUT = "\n\n# ── backtest"

EDITS = {
    # SQLite has no JSONB; bravo's variant type is JSONB on Postgres.
    "app/engines/scalper/models.py": [(_JSONB, "from app.db.models import JSONB\n")],
    "app/engines/gap_score_orb/models.py": [(_JSONB, "from app.db.models import JSONB\n")],
    # The original text says live orders are never sent. They are.
    "app/engines/scalper/engine.py": [(
        '''        "live_note": ("Live broker orders are not wired in this version — an index set to "
                      "live stays in paper execution here, by design. Nothing is sent to "
                      "the broker from the Scalper."),
''',
        '''        "live_note": ("An index set to live sends REAL orders to Zerodha when the app is out "
                      "of paper mode. Otherwise the signal runs as paper."),
'''), *SCALPER],
    "app/engines/gap_score_orb/engine.py": ORB,
    # Backtests replay years of option prices that only QuantFlux stores.
    "app/routes/oi_autotrade_routes.py": [
        ("from app.engines.oi_autotrade import backtest as BT\n", ""), (_BACKTEST_CUT, None)],
    "app/routes/scalper_routes.py": [
        ("from app.engines.scalper import backtest as BT\n", ""), (_BACKTEST_CUT, None)],
    "app/routes/gap_score_orb_routes.py": [
        ("from app.engines.gap_score_orb import backtest as BT\n", ""), (_BACKTEST_CUT, None),
        # No kill switch in bravo, by the user's choice.
        (_KILL_MODEL, ""), (_KILL_ROUTE, ""), ("    POST /kill                flip the kill switch\n", "")],
}


def ported(source: str, target: str) -> str:
    text = (QUANTFLUX / source).read_text(encoding="utf-8")
    for old, new in IMPORTS:
        text = text.replace(old, new)
    for old, new, *end in EDITS.get(target, []):
        if text.count(old) != 1:
            raise SystemExit(f"{source} changed: expected this text once in {target}: {old[:60]!r}")
        at = text.index(old)
        if new is None:
            text = text[:at] + "\n"
        elif new is CUT:
            text = text[:at] + text[text.index(end[0], at):]
        else:
            text = text.replace(old, new)
    return text


def out_of_date() -> list[str]:
    def current(t):
        p = BRAVO / t
        return p.read_text(encoding="utf-8") if p.exists() else None
    return [t for s, t in FILES.items() if current(t) != ported(s, t)]


def main() -> int:
    if "--check" in sys.argv:
        stale = out_of_date()
        print("\n".join(stale) if stale else "engines match QuantFlux plus the listed fixes")
        return bool(stale)
    for source, target in FILES.items():
        path = BRAVO / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ported(source, target), encoding="utf-8", newline="\n")
        if path.parent.parent.name == "engines":
            (path.parent / "__init__.py").touch()
    print(f"{len(FILES)} files written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
