#!/usr/bin/env python3
"""
NFL Scout Terminal v4.0 — Slate & Prop Feed Generator
- Pulls upcoming NFL scoreboard games from ESPN (America/Chicago)
- Automatically skips/prunes completed ("Final" / state == "post") games & their props
- Seeds the 9 NFL prop markets (RUSH_YDS, REC_YDS, RUSH_ATT, REC, RUSH_REC_YDS,
  PASS_YDS, TD, LONG_RUSH, LONG_REC) and syncs The Odds API NFL markets
"""

import argparse
import json
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests

ESPN_NFL_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
)
ESPN_NFL_ROSTER_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{team_id}/roster"
)
ODDS_API_NFL_EVENTS_URL = (
    "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/events"
)
ODDS_API_NFL_EVENT_ODDS_URL = (
    "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/events/{event_id}/odds"
)

NFL_MARKETS = {
    "player_rush_yds": "RUSH_YDS",
    "player_reception_yds": "REC_YDS",
    "player_rush_attempts": "RUSH_ATT",
    "player_receptions": "REC",
    "player_rush_reception_yds": "RUSH_REC_YDS",
    "player_pass_yds": "PASS_YDS",
    "player_anytime_td": "TD",
    "player_rush_longest": "LONG_RUSH",
    "player_reception_longest": "LONG_REC",
}

ALL_NFL_MARKET_CODES = [
    "RUSH_YDS",
    "REC_YDS",
    "RUSH_ATT",
    "REC",
    "RUSH_REC_YDS",
    "PASS_YDS",
    "TD",
    "LONG_RUSH",
    "LONG_REC",
]

DEFAULT_MARKET_LINES = {
    "RUSH_YDS": 64.5,
    "REC_YDS": 48.5,
    "RUSH_ATT": 13.5,
    "REC": 4.5,
    "RUSH_REC_YDS": 82.5,
    "PASS_YDS": 234.5,
    "TD": 0.5,
    "LONG_RUSH": 16.5,
    "LONG_REC": 22.5,
}

POSITION_DEFAULT_MARKETS = {
    "QB": {"PASS_YDS", "RUSH_YDS", "RUSH_ATT", "TD"},
    "RB": {"RUSH_YDS", "RUSH_ATT", "REC_YDS", "REC", "RUSH_REC_YDS", "TD", "LONG_RUSH"},
    "FB": {"RUSH_YDS", "RUSH_ATT", "TD"},
    "WR": {"REC_YDS", "REC", "TD", "LONG_REC"},
    "TE": {"REC_YDS", "REC", "TD", "LONG_REC"},
}

SKILL_POSITIONS = {"QB", "RB", "FB", "WR", "TE"}
EXCLUDED_POSITIONS = {
    "OT", "T", "C", "G", "OG", "OL",
    "DT", "NT", "DE", "DL",
    "LB", "ILB", "OLB", "MLB",
    "CB", "DB", "S", "FS", "SS",
    "K", "PK", "P", "LS",
}

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def slug_abbr(val: str, fallback: str = "NFL") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", str(val or "")).upper()
    return cleaned[:4] if cleaned else fallback


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"\b(jr\.?|sr\.?|ii|iii|iv|v)\b", "", str(name or "").lower())
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def is_game_final(comp: dict) -> bool:
    status_obj = comp.get("status") or {}
    status_type = status_obj.get("type") or {}
    state = str(status_type.get("state") or "").strip().lower()
    desc = str(status_type.get("description") or "").strip().lower()
    name = str(status_type.get("name") or "").strip().lower()
    if status_type.get("completed") is True:
        return True
    if state == "post" or desc == "final" or "final" in name:
        return True
    return False


def format_kickoff_cst(iso_str: str, tz_name: str = "America/Chicago") -> str:
    if not iso_str:
        return "TBD"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00")).astimezone(ZoneInfo(tz_name))
        return dt.strftime("%-I:%M %p CST")
    except Exception:
        return "TBD"


def fetch_day_scoreboard(yyyymmdd: str) -> dict:
    resp = requests.get(
        ESPN_NFL_SCOREBOARD_URL,
        params={"dates": yyyymmdd},
        headers=HTTP_HEADERS,
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json() or {}


def fetch_team_roster(team_id: str, cache: dict) -> list:
    if not team_id:
        return []
    if team_id in cache:
        return cache[team_id]
    try:
        resp = requests.get(
            ESPN_NFL_ROSTER_URL.format(team_id=team_id),
            headers=HTTP_HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json() or {}
        athletes = []
        for grp in data.get("athletes") or []:
            if isinstance(grp, dict) and isinstance(grp.get("items"), list):
                for item in grp["items"]:
                    if isinstance(item, dict):
                        athletes.append(item)
            elif isinstance(grp, dict):
                athletes.append(grp)
        cache[team_id] = athletes
        return athletes
    except Exception:
        cache[team_id] = []
        return []


def build_default_markets(pos: str = "FLEX") -> dict:
    allowed = POSITION_DEFAULT_MARKETS.get((pos or "FLEX").upper(), {"RUSH_YDS", "REC_YDS", "TD"})
    out = {}
    for code in ALL_NFL_MARKET_CODES:
        if code not in allowed:
            continue
        line_val = DEFAULT_MARKET_LINES[code]
        out[code] = {
            "line": line_val,
            "odds": "-110",
            "side": "OVER",
            "line_source": "MODEL_SEED",
            "best_over_line": line_val,
            "best_over_odds": "-110",
            "best_over_book": "MODEL",
            "best_under_line": line_val,
            "best_under_odds": "-110",
            "best_under_book": "MODEL",
            "l5": line_val,
            "l10": line_val,
            "l20": line_val,
            "szn": line_val,
            "venue_avg": line_val,
            "wo_star": line_val,
            "l10_logs": [int(round(line_val))] * 10,
            "l10_labels": [f"G{i}" for i in range(1, 11)],
            "score_33": 65,
            "verdict_33": "LEAN",
        }
    return out


def fetch_odds_api_nfl_props(
    odds_key: str,
    allowed_dates: set,
    tz_name: str = "America/Chicago",
    max_events: int = 24,
) -> dict:
    """Returns {(normalized_player_name, iso_date): {market_code: {...}}}."""
    if not odds_key:
        print("[WARN] ODDS_API_KEY not set; NFL markets will use MODEL_SEED defaults.")
        return {}
    tz = ZoneInfo(tz_name)
    props_map = {}
    try:
        ev_resp = requests.get(ODDS_API_NFL_EVENTS_URL, params={"apiKey": odds_key}, timeout=15)
        ev_resp.raise_for_status()
        events = ev_resp.json() or []
        print(f"[INFO] Odds API NFL events returned: {len(events)} (allowed_dates={sorted(allowed_dates)[:3]}...)")
    except Exception as exc:
        print(f"[WARN] NFL Odds API events fetch failed: {exc}")
        return {}

    dated_events = []
    other_events = []
    for ev in events:
        commence = ev.get("commence_time") or ""
        ev_date = ""
        if commence:
            try:
                ev_date = datetime.fromisoformat(commence.replace("Z", "+00:00")).astimezone(tz).strftime("%Y-%m-%d")
            except Exception:
                ev_date = ""
        if ev_date in allowed_dates:
            dated_events.append((ev_date, ev))
        else:
            other_events.append((ev_date, ev))

    ordered_events = (dated_events + other_events)[:max_events]
    market_keys = ",".join(NFL_MARKETS.keys())

    for iso_date, ev in ordered_events:
        event_id = ev.get("id")
        if not event_id or not iso_date:
            continue
        try:
            o_resp = requests.get(
                ODDS_API_NFL_EVENT_ODDS_URL.format(event_id=event_id),
                params={
                    "apiKey": odds_key,
                    "regions": "us",
                    "bookmakers": "draftkings,hardrockbet",
                    "markets": market_keys,
                    "oddsFormat": "american",
                },
                timeout=15,
            )
            if o_resp.status_code != 200:
                print(f"[WARN] Odds API event {event_id} returned HTTP {o_resp.status_code}: {o_resp.text[:160]}")
                continue
            payload = o_resp.json() or {}
        except Exception:
            continue

        for book in payload.get("bookmakers") or []:
            b_key = (book.get("key") or "").lower()
            if b_key not in ("draftkings", "hardrockbet"):
                continue
            b_label = "DK" if b_key == "draftkings" else "HRB"
            for mkt in book.get("markets") or []:
                code = NFL_MARKETS.get(mkt.get("key"))
                if not code:
                    continue
                for out in mkt.get("outcomes") or []:
                    side_lbl = (out.get("name") or "").strip().lower()
                    p_name = (out.get("description") or "").strip()
                    if not p_name or side_lbl not in ("over", "under"):
                        continue
                    norm_p = normalize_name(p_name)
                    entry = props_map.setdefault((norm_p, iso_date), {})
                    m_entry = entry.setdefault(code, {})
                    pt = out.get("point", DEFAULT_MARKET_LINES.get(code, 0.5))
                    price = int(out.get("price", -110))
                    odds_str = f"{price:+d}"
                    if side_lbl == "over":
                        m_entry["best_over_line"] = pt
                        m_entry["best_over_odds"] = odds_str
                        m_entry["best_over_book"] = b_label
                        m_entry["line"] = pt
                        m_entry["odds"] = odds_str
                        m_entry["line_source"] = "BOOK"
                    else:
                        m_entry["best_under_line"] = pt
                        m_entry["best_under_odds"] = odds_str
                        m_entry["best_under_book"] = b_label

    print(f"[INFO] Loaded live NFL book props for {len(props_map)} player-date entries.")
    return props_map


def select_skill_players(
    roster: list,
    norm_date: str,
    odds_lookup: dict,
    players_per_team: int,
    only_priced: bool,
) -> list:
    pos_priority = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "FB": 4}
    priced = []
    unpriced_by_pos = {"QB": [], "RB": [], "WR": [], "TE": [], "FB": [], "OTHER": []}

    for idx, ath in enumerate(roster):
        pos = (((ath.get("position") or {}).get("abbreviation")) or "").upper().strip()
        if pos in EXCLUDED_POSITIONS:
            continue
        p_name = ath.get("displayName") or ath.get("fullName") or ath.get("shortName")
        if not p_name:
            continue
        has_book_props = bool(odds_lookup.get((normalize_name(p_name), norm_date)))
        if has_book_props:
            priced.append((pos_priority.get(pos, 9), idx, ath))
            continue
        if only_priced:
            continue
        if pos in unpriced_by_pos:
            unpriced_by_pos[pos].append((idx, ath))
        elif not pos:
            unpriced_by_pos["OTHER"].append((idx, ath))

    priced.sort(key=lambda item: (item[0], item[1]))
    chosen = [ath for _, _, ath in priced[:players_per_team]]

    if len(chosen) < players_per_team and not only_priced:
        fallback_pool = []
        for pos_key, cap in [("QB", 1), ("RB", 2), ("WR", 2), ("TE", 1), ("FB", 1), ("OTHER", 1)]:
            for _, ath in unpriced_by_pos[pos_key][:cap]:
                fallback_pool.append((pos_priority.get(pos_key, 9), ath))
        fallback_pool.sort(key=lambda item: item[0])
        for _, ath in fallback_pool:
            if len(chosen) >= players_per_team:
                break
            if ath not in chosen:
                chosen.append(ath)

    return chosen


def generate_nfl_slate(
    days: int = 7,
    tz_name: str = "America/Chicago",
    players_per_team: int = 4,
    only_priced: bool = False,
) -> dict:
    tz = ZoneInfo(tz_name)
    today_cst = datetime.now(tz).date()
    allowed_dates = {(today_cst + timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(days)}
    odds_key = os.getenv("ODDS_API_KEY", "").strip()
    odds_lookup = fetch_odds_api_nfl_props(odds_key, allowed_dates=allowed_dates, tz_name=tz_name)
    roster_cache = {}

    games_out = []
    players_out = []
    seen_games = set()
    seen_players = set()

    for offset in range(days):
        day_dt = today_cst + timedelta(days=offset)
        iso_date = day_dt.strftime("%Y-%m-%d")
        yyyymmdd = day_dt.strftime("%Y%m%d")
        date_label = day_dt.strftime("%a, %b %d").replace(" 0", " ")

        try:
            payload = fetch_day_scoreboard(yyyymmdd)
        except Exception as exc:
            print(f"[WARN] NFL scoreboard fetch failed for {iso_date}: {exc}")
            continue

        for ev in payload.get("events") or []:
            competitions = ev.get("competitions") or []
            if not competitions:
                continue
            comp = competitions[0]

            if is_game_final(comp):
                continue

            competitors = comp.get("competitors") or []
            home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
            away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not home_c or not away_c:
                continue

            home_team = home_c.get("team") or {}
            away_team = away_c.get("team") or {}
            away_abbr = slug_abbr(away_team.get("abbreviation"), "AWY")
            home_abbr = slug_abbr(home_team.get("abbreviation"), "HME")
            game_id = f"{away_abbr}_{home_abbr}_{iso_date}"
            if game_id in seen_games:
                continue
            seen_games.add(game_id)

            status_desc = ((comp.get("status") or {}).get("type") or {}).get("description") or "Scheduled"
            odds_list = comp.get("odds") or []
            odds_obj = odds_list[0] if odds_list else {}
            spread_txt = odds_obj.get("details") or "TBD"
            total_val = odds_obj.get("overUnder")
            if total_val is None:
                total_val = 45.5
            venue_name = ((comp.get("venue") or {}).get("fullName")) or "NFL Stadium"

            games_out.append({
                "game_id": game_id,
                "date": iso_date,
                "date_label": date_label,
                "status": status_desc,
                "matchup": f"{away_abbr} @ {home_abbr}",
                "sport": "NFL",
                "half_minutes": 30.0,
                "away": {
                    "abbr": away_abbr,
                    "name": away_team.get("displayName") or away_abbr,
                    "record": ((away_c.get("records") or [{}])[0]).get("summary") or "",
                },
                "home": {
                    "abbr": home_abbr,
                    "name": home_team.get("displayName") or home_abbr,
                    "record": ((home_c.get("records") or [{}])[0]).get("summary") or "",
                },
                "kickoff_cst": format_kickoff_cst(ev.get("date"), tz_name),
                "venue": venue_name,
                "spread": spread_txt,
                "total": total_val,
                "halftime": {"is_live": False, "is_halftime": False, "away_1h": 0, "home_1h": 0},
            })

            for team_c, team_abbr, opp_abbr, venue_lbl in [
                (home_c, home_abbr, away_abbr, "Home"),
                (away_c, away_abbr, home_abbr, "Away"),
            ]:
                team_id = str((team_c.get("team") or {}).get("id") or "")
                roster = fetch_team_roster(team_id, roster_cache)
                if not roster:
                    continue

                selected = select_skill_players(
                    roster=roster,
                    norm_date=iso_date,
                    odds_lookup=odds_lookup,
                    players_per_team=players_per_team,
                    only_priced=only_priced,
                )

                for ath in selected:
                    p_name = ath.get("displayName") or ath.get("fullName") or ath.get("shortName")
                    if not p_name:
                        continue
                    p_id = re.sub(r"[^a-z0-9]+", "_", f"{p_name}_{team_abbr}_{iso_date}".lower()).strip("_")
                    if p_id in seen_players:
                        continue
                    seen_players.add(p_id)

                    pos_abbr = ((ath.get("position") or {}).get("abbreviation")) or "FLEX"
                    markets = build_default_markets(pos_abbr)
                    norm_p = normalize_name(p_name)
                    book_overrides = odds_lookup.get((norm_p, iso_date), {})
                    for code, vals in book_overrides.items():
                        if code not in markets:
                            base_line = vals.get("line", DEFAULT_MARKET_LINES.get(code, 0.5))
                            markets[code] = {
                                "line": base_line,
                                "odds": vals.get("odds", "-110"),
                                "side": "OVER",
                                "line_source": "BOOK",
                                "best_over_line": base_line,
                                "best_over_odds": vals.get("odds", "-110"),
                                "best_over_book": vals.get("best_over_book", "DK"),
                                "best_under_line": base_line,
                                "best_under_odds": vals.get("best_under_odds", "-110"),
                                "best_under_book": vals.get("best_under_book", "DK"),
                                "l5": base_line,
                                "l10": base_line,
                                "l20": base_line,
                                "szn": base_line,
                                "venue_avg": base_line,
                                "wo_star": base_line,
                                "l10_logs": [int(round(base_line))] * 10,
                                "l10_labels": [f"G{i}" for i in range(1, 11)],
                                "score_33": 65,
                                "verdict_33": "LEAN",
                            }
                        markets[code].update(vals)

                    players_out.append({
                        "id": p_id,
                        "name": p_name,
                        "headshot_url": ((ath.get("headshot") or {}).get("href")) or "",
                        "team": team_abbr,
                        "opp": opp_abbr,
                        "sport": "NFL",
                        "game_id": game_id,
                        "date": iso_date,
                        "date_label": date_label,
                        "pos": pos_abbr,
                        "venue": venue_lbl,
                        "step0_trigger": "0A/0B NFL Slate Pool",
                        "snap_share": 0.72,
                        "target_share": 0.22,
                        "rush_share": 0.55,
                        "injury_note": f"{venue_lbl} • {venue_name}",
                        "markets": markets,
                        "halftime_1h": {
                            "SNAP_PCT": 0.0,
                            "RUSH_ATT": 0,
                            "RUSH_YDS": 0,
                            "REC": 0,
                            "REC_YDS": 0,
                            "PASS_YDS": 0,
                            "TD": 0,
                            "LONG_RUSH": 0,
                            "LONG_REC": 0,
                            "live_lines": {},
                        },
                    })

    end_dt = today_cst + timedelta(days=max(0, days - 1))
    slate_title = (
        f"{today_cst.strftime('%b %d').replace(' 0', ' ')} – "
        f"{end_dt.strftime('%b %d, %Y').replace(' 0', ' ')} (Auto NFL Slate)"
    )
    return {
        "slate_date": slate_title,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rules_version": "4.0",
        "sport": "NFL",
        "half_minutes": 30.0,
        "live_games_active": False,
        "games": games_out,
        "players": players_out,
    }


def main():
    parser = argparse.ArgumentParser(description="Generate NFL today_slate.json")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--tz", default="America/Chicago")
    parser.add_argument("--players-per-team", type=int, default=4)
    parser.add_argument("--only-priced", action="store_true", help="Only include players with live Odds API props")
    parser.add_argument("--out", default="today_slate.json")
    args = parser.parse_args()

    slate = generate_nfl_slate(
        days=args.days,
        tz_name=args.tz,
        players_per_team=args.players_per_team,
        only_priced=args.only_priced,
    )
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(slate, f, indent=2)
    print(f"[SUCCESS] Saved {args.out} ({len(slate['games'])} NFL games, {len(slate['players'])} players).")


if __name__ == "__main__":
    main()
