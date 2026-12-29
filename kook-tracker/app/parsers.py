import datetime
import json
import re
from collections import defaultdict
from itertools import product

from config import Config

from app import client

_MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


# =============================================================================
#                         Utilities
# =============================================================================
class EventNotReady(Exception):
    pass


class ParserError(Exception):
    def __init__(self, url: str, message: str) -> None:
        super().__init__(f"Request to page {url} failed: {message}")


def _get_date(year, month, day):
    return datetime.datetime.strptime(
        "{}-{}-{}".format(year, month, day), "%Y-%m-%d"
    )


# =============================================================================
#                      Season Page Parsers
# =============================================================================
def get_season_url(season):
    return f"{Config.MAIN_URL}/events/{season.year}/mct?all=1"


def get_event_data_from_season_homepage(season_url):
    url_split = season_url.split("/")
    year = int(url_split[url_split.index("events") + 1])

    soup = client(season_url)
    event_table = soup.find("table", class_="tableType-event")
    even_rows = event_table.find_all("tr", class_="even")
    odd_rows = event_table.find_all("tr", class_="odd")
    if len(even_rows) < len(odd_rows):
        even_rows.append(None)
    rows = [row for pair in zip(odd_rows, even_rows) for row in pair if row]

    data = []
    for row in rows:
        id = int(row.attrs["class"][0].split("-")[1])

        # TODO: dealing with the year here is nontrivial if it
        # occurs in the year before or after the intended season
        # (e.g. first event of 2021 season is in Dec. 2020),
        # since it's included with the month headers grouping events.
        # I don't think we ever use it, so I'm not too worried about
        # it at the moment, but could be problematic down the line
        # so noting for posterity
        month, start_day, _ = row.find(
            "td", class_="event-date-range"
        ).text.split(maxsplit=2)

        month = _MONTHS.index(month) + 1
        start_date = _get_date(year, month, start_day)

        status = (
            row.find("span", class_="event-status").find("span").text.lower()
        )

        link = row.find("a", class_="event-schedule-details__event-name")
        if link is not None:
            link = link.attrs["href"]
        data.append(
            {
                "id": id,
                "start_date": start_date,
                "status": status,
                "link": link,
            }
        )
    return data


def get_event_ids(season_url, event_names=None):
    """
    Finds the WSL ids assigned to the given `event_names` for the season hosted
    at `season_url`
    Parameters
    -------------------------
    season_url: str
        a valid WSL website URL corresponding to the main page for a Men's
        Championship Tour season
    event_names: str or array_like(str) or None
        either a single string event name or an iterable of string
        event names for which to find ids. Valid events are those
        with links to event pages. If left as None, will find ids
        for all currently valid events in a season. Otherwise, if
        any specified events are not valid, a `ValueError` will be
        raised

    Returns
    -------------------------
    event_ids: dict
        dictionary mapping event names to WSL assigned ids
    """

    if isinstance(event_names, str):
        event_names = [event_names]

    base = "/".join(season_url.split("/")[:3])
    event_data = get_event_data_from_season_homepage(season_url)
    event_ids = {}
    for data in event_data:
        if data["link"] is None:
            continue

        for i in range(2):
            try:
                event_id, event_name = data["link"].split("/")[-3:-1]
                event_id = int(event_id)
            except ValueError as exc:
                if "invalid literal" in str(exc) and i == 0:
                    soup = client(data["link"])
                    header = soup.find("h1", class_="event-information__title")
                    link = header.find("a").attrs["href"]
                    if not link.startswith("http"):
                        link = base + link
                    data["link"] = link
                else:
                    raise
            else:
                if event_names is None or event_name in event_names:
                    event_ids[event_name] = event_id
                break
        else:
            raise ValueError(
                "Event link with start date {} has broken link {}".format(
                    data["start_date"], data["link"]
                )
            )

    # if event names are specifically requested
    # and they couldn't be found, raise an error
    if event_names is not None and any(
        [name not in event_ids for name in event_names]
    ):
        missing_names = [name for name in event_names if name not in event_ids]
        raise ValueError(
            "Could not find valid links for events {}".format(
                ", ".join(missing_names)
            )
        )

    return event_ids


# =============================================================================
#                    Event Page parsers
# =============================================================================
def get_event_stat_id(event_id, event_year, event_name):
    url = Config.MAIN_URL + "/events/{}/ct/{}/{}/results".format(
        event_year, event_id, event_name
    )

    soup = client(url)
    buttons = soup.find_all("div", class_="post-event-watch-round-nav__item")
    for button in buttons:
        span = button.find("span", class_="round-name")
        if span.text != "Men's Heats":
            continue

        target = button.find("a")["href"]
        match = re.search("(?<=statEventId=)[0-9]+", target)
        if match is None:
            continue
        stat_id = int(match.group(0))
        break
    else:
        raise ValueError(
            "Couldn't find stat ID for event {} {}".format(
                event_name, event_year
            )
        )
    return stat_id


def get_event_url(event):
    return Config.MAIN_URL + "/events/{}/ct/{}/{}".format(
        event.year, event.id, event.name
    )


def get_event_results_url(event):
    return get_event_url(event) + f"/results?statEventId={event.stat_id}"


def get_event_data_from_event_homepage(event):
    event_url = get_event_results_url(event)
    url_split = event_url.split("/")
    year = int(url_split[url_split.index("events") + 1])
    soup = client(event_url)

    try:
        event_status = (
            soup.find("span", class_="status-module__status")
            .text.strip("\n")
            .lower()
        )
    except AttributeError:
        if soup.find("div", id="live-strip") is not None:
            return "live", datetime.datetime.now()
        else:
            raise ValueError("Event homepage is off")

    # we don't actually need the start date if the event
    # has already started to just return a dummy date
    if event_status == "live":
        return event_status, datetime.datetime.now()

    month, start_day, year = soup.find(
        "span", class_="event-information__meta-item--date-range"
    ).text.split(maxsplit=2)
    month = _MONTHS.index(month) + 1
    year = year.split(",")[-1].strip()
    start_date = _get_date(year, month, start_day)

    return event_status, start_date


# =============================================================================
#                       Round Page parsers
# =============================================================================
def get_round_url(round_):
    url = get_event_results_url(round_.event)
    return url + f"&roundId={round_.id}"


def get_round_ids(event):
    event_url = get_event_results_url(event)
    soup = client(event_url)
    round_link_divs = soup.find_all(
        "div", class_="post-event-watch-round-nav__item"
    )

    if len(round_link_divs) == 0:
        raise EventNotReady

    round_ids = []
    for div in round_link_divs:
        link = div.find("a")
        try:
            metadata = link.attrs["data-gtm-event"]
        except KeyError:
            continue
        else:
            metadata = json.loads(metadata)

        try:
            metadata = metadata[0]
        except KeyError:
            pass
        round_id = int(metadata["round_ids"])
        round_ids.append(round_id)

    if len(round_ids) == 0:
        raise ValueError(
            "Couldn't find any round ids in round divs:\n {}".format(
                "\n\n".join(map(str, round_link_divs))
            )
        )

    return sorted(list(set(round_ids)))


def find_heat_divs(round_url, heat_id=None):
    attrs = {"data-heat-id": heat_id} if heat_id is not None else None

    heat_types = ["heat", "wave-pool-hybrid"]
    bracket_types = ["grid", "bracket-stage"]
    it = product(heat_types, bracket_types)
    classes = [f"post-event-watch-{i}-{j}__heat" for i, j in it]

    divs = client(round_url).find_all("div", class_=classes, attrs=attrs)
    if not divs:
        raise ParserError(
            round_url,
            "No heat divs of classes {} with attribute 'data-heat-id'".format(
                ", ".join([f"'{i}'" for i in classes])
            ),
        )

    if heat_id is None:
        return divs
    return divs[0]


def get_heat_ids(round_url):
    heat_divs = find_heat_divs(round_url)
    heat_ids = []
    for div in heat_divs:
        try:
            heat_id = div.attrs["data-heat-id"]
        except KeyError:
            print(div)
            continue
            raise ParserError(
                round_url,
                "Heat div missing attr 'data-heat-id'. "
                "Available attrs are {}".format(
                    json.dumps(div.attrs, indent=4)
                ),
            )
        heat_ids.append(int(heat_id))
    return heat_ids


def get_heat_status(heat_div):
    for cls in heat_div.attrs["class"]:
        match = re.search(r"(?<=--status-)\w+$", cls)
        if match is not None:
            status = match.group(0)
            break
    else:
        return 0

    if status == "upcoming":
        return 0
    elif status == "over":
        return 2
    else:
        return 1


def _get_advancement(classes) -> bool | None:
    """Read the result for this athlete, if WSL supplied one."""
    if "hot-heat-athlete--eliminated" in classes:
        return False
    if "hot-heat-athlete--advance-winner" in classes:
        return True
    if "hot-heat-athlete--waves-0" in classes:
        return False
    return None


def _parse_heat(heat, *, full_names=False):
    status = get_heat_status(heat)
    name_class = "hot-heat-athlete__name"
    if full_names:
        name_class += "--full"
    names = heat.find_all("div", class_=name_class)
    score_class = "hot-heat-athlete__score"
    scores = heat.find_all("div", class_=score_class)

    results = []
    for index, name_div in enumerate(names):
        name = name_div.text
        if full_names:
            parts = name.split()
            name = parts[0][0] + ". " + parts[-1]

        # Keep each score with its athlete even if a DQ has no score.
        athlete = name_div.find_parent("div", class_="hot-heat-athlete")
        if athlete is not None:
            score_div = athlete.find("div", class_=score_class)
            advanced = _get_advancement(athlete["class"])
        else:
            # Older layouts list names and scores without an athlete div.
            score_div = scores[index] if index < len(scores) else None
            advanced = None

        try:
            score = float(score_div.text if score_div else "")
            if full_names:
                score = round(score, 2)
        except ValueError:
            # No waves yet is different from a heat that hasn't started.
            score = None if status == 0 else 0
        results.append((name, score, advanced))
    return status, results


def get_heat_data(round_url, heat_id):
    return _parse_heat(find_heat_divs(round_url, heat_id), full_names=True)


def parse_bracket(round_url):
    import re as _re

    base_round_id = int(_re.search(r"roundId=(\d+)", round_url).group(1))

    soup = client(round_url)
    rounds = defaultdict(dict)
    columns = soup.find_all("div", class_="bracket-stage-round")

    # data-pickem-gtm is no longer populated; use data-heat-id
    # / data-round-number instead. The minimum data-round-number
    # in the bracket corresponds to the round whose ID is encoded
    # in the URL (base_round_id); subsequent numbers increment the
    # round ID by 1.
    all_heats = [
        h
        for col in columns
        for h in col.find_all(
            "div", class_="post-event-watch-heat-bracket-stage__heat"
        )
    ]
    round_numbers = [int(h.get("data-round-number", 0)) for h in all_heats]
    min_round_number = min(round_numbers) if round_numbers else 0

    seen = set()
    for heat in all_heats:
        heat_id = int(heat.get("data-heat-id"))
        if heat_id in seen:
            continue
        seen.add(heat_id)

        rnum = int(heat.get("data-round-number", min_round_number))
        round_id = base_round_id + (rnum - min_round_number)
        rounds[round_id][heat_id] = _parse_heat(heat)

    return rounds
