#!/usr/bin/env python3
"""
NFL Scout Terminal v4.0 — Slate & Prop Feed Generator
- Pulls upcoming NFL scoreboard games from ESPN (America/Chicago)
- Automatically skips/prunes completed ("Final" / state == "post") games & their props
- Keeps only live sportsbook markets (DK + HRB) side-by-side in each market's `books` dict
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


def _finalize_live_market(code: str, raw_entry: dict) -> dict:
    """Builds a live book market with both DK and HRB preserved in `books`."""
    books = raw_entry.get("books") or {}
    dk = books.get("DK") or {}
    hrb = books.get("HRB") or {}

    over_candidates = []
    for b_code, b_data in [("DK", dk), ("HRB", hrb)]:
        if b_data.get("over_line") is not None:
            over_candidates.append((b_code, float(b_data["over_line"]), b_data["over_line"], b_data.get("over_odds", "-110")))

    under_candidates = []
    for b_code, b_data in [("DK", dk), ("HRB", hrb)]:
        if b_data.get("under_line") is not None:
            under_candidates.append((b_code, float(b_data["under_line"]), b_data["under_line"], b_data.get("under_odds", "-110")))

    # Lower over_line is more favorable for OVER; higher under_line is more favorable for UNDER
    if over_candidates:
        over_candidates.sort(key=lambda item: item[1])
        best_over_book, _, best_over_line, best_over_odds = over_candidates[0]
    else:
        fallback_line = raw_entry.get("line", DEFAULT_MARKET_LINES.get(code, 0.5))
        best_over_book = "DK" if "DK" in books else "HRB"
        best_over_line = fallback_line
        best_over_odds = "-110"

    if under_candidates:
        under_candidates.sort(key=lambda item: item[1], reverse=True)
        best_under_book, _, best_under_line, best_under_odds = under_candidates[0]
    else:
        best_under_book = best_over_book
        best_under_line = best_over_line
        best_under_odds = "-110"

    line_val = best_over_line
    odds_val = best_over_odds

    return {
        "line": line_val,
        "odds": odds_val,
        "side": "OVER",
        "line_source": "BOOK",
        "best_over_line": best_over_line,
        "best_over_odds": best_over_odds,
        "best_over_book": best_over_book,
        "best_under_line": best_under_line,
        "best_under_odds": best_under_odds,
        "best_under_book": best_under_book,
        "books": books,
        "l5": line_val,
        "l10": line_val,
        "l20": line_val,
        "szn": line_val,
        "venue_avg": line_val,
        "wo_star": line_val,
        "l10_logs": [int(round(float(line_val)))] * 10,
        "l10_labels": [f"G{i}" for i in range(1, 11)],
        "score_33": 65,
        "verdict_33": "LEAN",
    }

def fetch_nfl_athlete_gamelog(athlete_id: str, cache: dict) -> list[dict]:
    if not athlete_id:
        return []
    if athlete_id in cache:
        return cache[athlete_id]
    url = (
        f"https://site.web.api.espn.com/apis/common/v3/sports/"
        f"football/nfl/athletes/{athlete_id}/gamelog"
    )
    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json() or {}
    except Exception:
        cache[athlete_id] = []
        return []

    names = [str(n).strip().lower() for n in (data.get("names") or [])]
    events = data.get("events") or {}
    rows = []

    for season_block in data.get("seasonTypes") or []:
        for cat in season_block.get("categories") or []:
            for ev in cat.get("events") or []:
                eid = str(ev.get("eventId") or "")
                meta = events.get(eid) or {}
                stats = ev.get("stats") or []
                stat_map = {names[i]: stats[i] for i in range(min(len(names), len(stats)))}
                opp_abbr = slug_abbr((meta.get("opponent") or {}).get("abbreviation"), "")
                at_vs = "@" if meta.get("atVs") == "@" else "vs"
                iso_day = str(meta.get("gameDate") or "")[:10]
                mm_dd = iso_day[5:] if len(iso_day) == 10 else ""
                rows.append({
                    "date": mm_dd,
                    "opp": f"{at_vs} {opp_abbr}".strip() if opp_abbr else "",
                    "stats": stat_map,
                })

    cache[athlete_id] = rows
    return rows


def _parse_stat_num(val):
    if val is None:
        return None
    txt = str(val).replace(",", "").strip()
    if txt in ("", "--", "-"):
        return None
    try:
        return float(txt)
    except ValueError:
        return None


def _market_stat_value(stat_map: dict, code: str):
    keys_by_market = {
        "PASS_YDS": ("passingyards", "pass_yds", "yds"),
        "RUSH_YDS": ("rushingyards", "rush_yds", "yds"),
        "RUSH_ATT": ("rushingattempts", "rush_att", "att"),
        "REC": ("receptions", "rec"),
        "REC_YDS": ("receivingyards", "rec_yds", "yds"),
        "LONG_RUSH": ("longrushing", "long_rush", "lng"),
        "LONG_REC": ("longreceiving", "long_rec", "lng"),
    }
    for k in keys_by_market.get(code, ()):
        if k in stat_map:
            num = _parse_stat_num(stat_map[k])
            if num is not None:
                return num
    return None
def fetch_odds_api_nfl_props(
    odds_key: str,
    allowed_dates: set,
    tz_name: str = "America/Chicago",
    max_events: int = 24,
) -> dict:
    """Returns {(normalized_player_name, iso_date): {market_code: finalized_market_dict}}."""
    if not odds_key:
        print("[WARN] ODDS_API_KEY not set; no live NFL book props loaded.")
        return {}
    tz = ZoneInfo(tz_name)
    raw_map = {}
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
                    pt = out.get("point")
                    if pt is None:
                        continue
                    norm_p = normalize_name(p_name)
                    entry = raw_map.setdefault((norm_p, iso_date), {})
                    m_entry = entry.setdefault(code, {"books": {}})
                    book_slot = m_entry["books"].setdefault(b_label, {})
                    price = int(out.get("price", -110))
                    odds_str = f"{price:+d}"
                    if side_lbl == "over":
                        book_slot["over_line"] = pt
                        book_slot["over_odds"] = odds_str
                    else:
                        book_slot["under_line"] = pt
                        book_slot["under_odds"] = odds_str

    props_map = {}
    for key_pair, market_dict in raw_map.items():
        built = {}
        for code, m_entry in market_dict.items():
            if m_entry.get("books"):
                built[code] = _finalize_live_market(code, m_entry)
        if built:
            props_map[key_pair] = built

    print(f"[INFO] Loaded live NFL book props for {len(props_map)} player-date entries.")
    return props_map


def select_priced_players(roster: list, norm_date: str, odds_lookup: dict, players_per_team: int) -> list:
    pos_priority = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "FB": 4}
    priced = []

    for idx, ath in enumerate(roster):
        pos = (((ath.get("position") or {}).get("abbreviation")) or "").upper().strip()
        if pos in EXCLUDED_POSITIONS:
            continue
        p_name = ath.get("displayName") or ath.get("fullName") or ath.get("shortName")
        if not p_name:
            continue
        if odds_lookup.get((normalize_name(p_name), norm_date)):
            priced.append((pos_priority.get(pos, 9), idx, ath))

    priced.sort(key=lambda item: (item[0], item[1]))
    return [ath for _, _, ath in priced[:players_per_team]]


def generate_nfl_slate(
    days: int = 7,
    tz_name: str = "America/Chicago",
    players_per_team: int = 4,
) -> dict:
    tz = ZoneInfo(tz_name)
    today_cst = datetime.now(tz).date()
    allowed_dates = {(today_cst + timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(days)}
    odds_key = os.getenv("ODDS_API_KEY", "").strip()
    odds_lookup = fetch_odds_api_nfl_props(odds_key, allowed_dates=allowed_dates, tz_name=tz_name)
    roster_cache = {}
    gamelog_cache = {}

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

                selected = select_priced_players(
                    roster=roster,
                    norm_date=iso_date,
                    odds_lookup=odds_lookup,
                    players_per_team=players_per_team,
                )

                for ath in selected:
                    p_name = ath.get("displayName") or ath.get("fullName") or ath.get("shortName")
                    if not p_name:
                        continue
                    p_id = re.sub(r"[^a-z0-9]+", "_", f"{p_name}_{team_abbr}_{iso_date}".lower()).strip("_")
                    if p_id in seen_players:
                        continue
                    seen_players.add(p_id)

                    norm_p = normalize_name(p_name)
                    markets = dict(odds_lookup.get((norm_p, iso_date)) or {})
                    if not markets:
                        continue
                    athlete_id = str(ath.get("id") or "").strip()
                    if not athlete_id:
                        m = re.search(r"/players/full/(\d+)\.png", ((ath.get("headshot") or {}).get("href")) or "")
                        if m:
                            athlete_id = m.group(1)

                    gamelog_rows = fetch_nfl_athlete_gamelog(athlete_id, gamelog_cache)
                    if gamelog_rows:
                        for code, m_obj in markets.items():
                            vals, labels, opps = [], [], []
                            for row in gamelog_rows:
                                val = _market_stat_value(row.get("stats") or {}, code)
                                if val is not None:
                                    vals.append(round(val, 1) if val % 1 else int(val))
                                    labels.append(row.get("date") or "")
                                    opps.append(row.get("opp") or "")
                            if not vals:
                                continue

                            m_obj["szn_logs"] = vals
                            m_obj["szn_labels"] = labels
                            m_obj["szn_opponents"] = opps

                            m_obj["l20_logs"] = vals[-20:]
                            m_obj["l20_labels"] = labels[-20:]
                            m_obj["l20_opponents"] = opps[-20:]

                            m_obj["l10_logs"] = vals[-10:]
                            m_obj["l10_labels"] = labels[-10:]
                            m_obj["l10_opponents"] = opps[-10:]

                            l5_vals = vals[-5:]
                            m_obj["l5"] = round(sum(l5_vals) / len(l5_vals), 1)
                            m_obj["l10"] = round(sum(m_obj["l10_logs"]) / len(m_obj["l10_logs"]), 1)
                            m_obj["l20"] = round(sum(m_obj["l20_logs"]) / len(m_obj["l20_logs"]), 1)
                            m_obj["szn"] = round(sum(vals) / len(vals), 1)

                            opp_clean = slug_abbr(opp_abbr, "")
                            h2h_vals = [
                                v for v, o in zip(vals, opps)
                                if opp_clean and opp_clean in slug_abbr(o, "")
                            ]
                            if h2h_vals:
                                m_obj["h2h"] = round(sum(h2h_vals) / len(h2h_vals), 1)
                    pos_abbr = ((ath.get("position") or {}).get("abbreviation")) or "FLEX"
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
                        "step0_trigger": "0A/0B Live Book Pool",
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
    parser.add_argument("--out", default="today_slate.json")
    args = parser.parse_args()

    slate = generate_nfl_slate(
        days=args.days,
        tz_name=args.tz,
        players_per_team=args.players_per_team,
    )
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(slate, f, indent=2)
    print(f"[SUCCESS] Saved {args.out} ({len(slate['games'])} NFL games, {len(slate['players'])} players).")


if __name__ == "__main__":
    main()
