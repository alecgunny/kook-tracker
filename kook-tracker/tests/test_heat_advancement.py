import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from flask import Flask

from app import db, parsers, routes
from app.models import wsl


class HeatAdvancementTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
        db.init_app(app)
        self.enterContext(app.app_context())
        db.create_all()
        event = wsl.Event(id=1, year=2026)
        round_ = wsl.Round(id=2, event=event, number=0, completed=True)
        self.heat = wsl.Heat(id=3, round=round_)
        db.session.add(self.heat)
        db.session.commit()

    def parse(self, rows, *, grid=False, status="over"):
        layout = "grid" if grid else "bracket-stage"
        suffix = "--full" if grid else ""
        html = f"""
        <div class="bracket-stage-round">
          <div data-heat-id="3" data-round-number="1"
               class="post-event-watch-heat-{layout}__heat
                      heat--status-{status}">
        """
        for name, score, marker in rows:
            classes = f"hot-heat-athlete--{marker}" if marker else ""
            score_div = (
                f'<div class="hot-heat-athlete__score">{score}</div>'
                if score is not None
                else ""
            )
            row = f'<div class="hot-heat-athlete__name{suffix}">{name}</div>'
            row += score_div
            if marker is not None:
                row = f'<div class="hot-heat-athlete {classes}">{row}</div>'
            html += row
        page = BeautifulSoup(html + "</div></div>", "html.parser")
        with patch.object(parsers, "client", return_value=page):
            if grid:
                data = parsers.get_heat_data("?roundId=2", 3)
            else:
                data = parsers.parse_bracket("?roundId=2")[2][3]
        self.heat.update_with_status_and_scores(*data)
        db.session.commit()
        db.session.expire_all()

    def check_winners(self, expected):
        event = self.heat.round.event
        rows = routes._build_athlete_rows(event, [])
        results = rows[0]["heats"][0]["results"]
        winners = {row["name"] for row in results if row["winner"]}
        self.assertEqual(winners, expected)
        for result in self.heat.athletes:
            points, _, winner = routes._compute_athlete_event_score(
                result.athlete, event.id, 6, event.year
            )
            advanced = result.athlete.name in expected
            self.assertEqual(winner, advanced)
            self.assertEqual(points, 1000 if advanced else 500)

    def test_tied_bracket(self):
        self.parse(
            [
                ("A. One", 12.5, "eliminated"),
                ("B. Two", 12.5, "advance-winner"),
            ]
        )
        self.check_winners({"B. Two"})

    def test_disqualified_high_scorer_in_grid(self):
        self.parse(
            [("Alex One", 15, "eliminated"), ("Bo Two", 10, "advance-winner")],
            grid=True,
        )
        self.check_winners({"B. Two"})

    def test_missing_score_does_not_shift_the_other_score(self):
        self.parse(
            [("A. One", None, "eliminated"), ("B. Two", 9, "advance-winner")]
        )
        self.assertEqual(
            {r.athlete.name: r.score for r in self.heat.athletes},
            {"A. One": 0, "B. Two": 9},
        )
        self.check_winners({"B. Two"})

    def test_only_winner_marked_in_a_tie(self):
        self.parse([("A. One", 12, ""), ("B. Two", 12, "advance-winner")])
        self.check_winners({"B. Two"})

    def test_three_surfers_can_have_two_advancers(self):
        self.parse(
            [
                ("A. One", 15, "advance-winner"),
                ("B. Two", 11, "advance-winner"),
                ("C. Three", 11, "eliminated"),
            ]
        )
        self.check_winners({"A. One", "B. Two"})

    def test_live_heat_waits_for_the_final_result(self):
        self.parse(
            [("A. One", 12, "advance-winner"), ("B. Two", "-", "waves-0")],
            status="live",
        )
        self.check_winners(set())
        self.parse(
            [("A. One", 12, "eliminated"), ("B. Two", 12, "advance-winner")]
        )
        self.check_winners({"B. Two"})

    def test_legacy_layout_without_athlete_divs_uses_scores(self):
        self.parse([("A. One", 13, None), ("B. Two", 10, None)])
        self.check_winners({"A. One"})
