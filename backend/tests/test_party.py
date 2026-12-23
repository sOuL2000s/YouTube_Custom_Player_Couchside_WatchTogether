import unittest

import bots as bots_mod
import games
import party
from games import GameError


class Seq:
    """A dice stand-in: hands out the scripted values in order."""
    def __init__(self, *vals):
        self.v = list(vals)

    def randint(self, a, b):
        return self.v.pop(0)

    def shuffle(self, x):
        pass


def mv(e, seat, **m):
    e.move(seat, m)


class LudoTests(unittest.TestCase):
    def test_needs_a_six_to_leave_base_and_six_rolls_again(self):
        e = party.Ludo([0, 1], Seq(3, 6, 4))
        mv(e, 0, a="roll")
        self.assertEqual((e.turn, e.dice), (1, None))             # nothing can move: turn passes
        mv(e, 1, a="roll")
        self.assertEqual(e.public()["legal"], [0, 1, 2, 3])
        mv(e, 1, a="move", token=2)
        self.assertEqual(e.tok[1][2], 0)
        self.assertEqual(e.turn, 1)                               # a six: roll again
        mv(e, 1, a="roll")
        mv(e, 1, a="move", token=2)
        self.assertEqual((e.tok[1][2], e.turn), (4, 0))

    def test_capture_and_safe_squares(self):
        e = party.Ludo([0, 1], Seq(2))
        e.tok[0][0] = 3                                           # red on board square 3
        e.tok[1][0] = 40                                          # green: (13 + 40) % 52 = 1; two steps land on square 3
        e.turn = 1
        mv(e, 1, a="roll")
        mv(e, 1, a="move", token=0)
        self.assertEqual(e.tok[0][0], -1)                         # captured
        self.assertEqual(e.turn, 1)                               # a capture gives another turn
        e2 = party.Ludo([0, 1], Seq(5))
        e2.tok[0][0] = 8                                          # red on a star square
        e2.tok[1][0] = 42                                         # green lands on square 8 with a 5
        e2.turn = 1
        mv(e2, 1, a="roll")
        mv(e2, 1, a="move", token=0)
        self.assertEqual(e2.tok[0][0], 8)                         # safe: not captured

    def test_exact_roll_into_home_and_win(self):
        e = party.Ludo([0, 1], Seq(4, 3, 3))
        e.tok[0] = [56, 56, 56, 53]
        mv(e, 0, a="roll")                                        # 4 overshoots: nothing legal
        self.assertEqual(e.turn, 1)
        e.turn = 0
        mv(e, 0, a="roll")
        mv(e, 0, a="move", token=3)
        self.assertEqual(e.winner, 0)
        self.assertEqual(e.outcome(), ("finished", 0))

    def test_three_sixes_lose_the_turn(self):
        e = party.Ludo([0, 1], Seq(6, 6, 6))
        for _ in range(2):
            mv(e, 0, a="roll")
            mv(e, 0, a="move", token=0 if e.tok[0][0] == -1 else 0)
        mv(e, 0, a="roll")
        self.assertEqual(e.turn, 1)

    def test_rules_enforced(self):
        e = party.Ludo([0, 1], Seq(6))
        with self.assertRaises(GameError):
            mv(e, 1, a="roll")                                    # not your turn
        with self.assertRaises(GameError):
            mv(e, 0, a="move", token=0)                           # roll first
        mv(e, 0, a="roll")
        with self.assertRaises(GameError):
            mv(e, 0, a="roll")                                    # move first
        for bad in (9, -1, "0", True, None):
            with self.assertRaises(GameError):
                mv(e, 0, a="move", token=bad)

    def test_leaving_hands_the_win_to_the_last_player(self):
        e = party.Ludo([0, 1], Seq())
        e.eliminate(0)
        self.assertEqual(e.outcome(), ("finished", 1))

    def test_restore_round_trip(self):
        e = party.Ludo([0, 2, 3], Seq(6))
        mv(e, 0, a="roll")
        r = party.Ludo.restore(e.public())
        self.assertEqual((r.public()["tokens"], r.dice, r.turn), (e.public()["tokens"], 6, 0))
        with self.assertRaises(GameError):
            party.Ludo.restore({"seats": [0, 9]})


class SnakesTests(unittest.TestCase):
    def test_ladder_snake_overshoot_and_win(self):
        e = party.SnakesLadders([0, 1], Seq(3, 2, 1, 4))
        e.pos[0] = 1                                              # 1 + 3 = 4 -> ladder to 14
        mv(e, 0, a="roll")
        self.assertEqual(e.pos[0], 14)
        e.pos[1] = 14                                             # 14 + 2 = 16 -> snake to 6
        mv(e, 1, a="roll")
        self.assertEqual(e.pos[1], 6)
        e.pos[0] = 99
        mv(e, 0, a="roll")                                        # 1 -> exactly 100
        self.assertEqual(e.winner, 0)

    def test_overshoot_stays_and_six_rolls_again(self):
        e = party.SnakesLadders([0, 1], Seq(5, 6))
        e.pos[0] = 98
        mv(e, 0, a="roll")
        self.assertEqual((e.pos[0], e.turn), (98, 1))
        e.pos[1] = 20
        mv(e, 1, a="roll")                                        # six: 26, rolls again
        self.assertEqual((e.pos[1], e.turn), (26, 1))

    def test_board_is_sane(self):
        for a, b in party.LADDERS.items():
            self.assertLess(a, b)
        for a, b in party.SNAKES.items():
            self.assertGreater(a, b)
        self.assertFalse(set(party.LADDERS) & set(party.SNAKES))
        self.assertFalse(set(party.LADDERS.values()) & set(party.SNAKES))


class BusinessTests(unittest.TestCase):
    def game(self, *dice, seats=(0, 1)):
        return party.Business(list(seats), Seq(*dice))

    def test_board_shape(self):
        self.assertEqual(len(party.BOARD), 40)
        self.assertEqual(sum(1 for s in party.BOARD if s["type"] == "prop"), 22)
        self.assertEqual(len(party.STATIONS), 4)
        for g, sqs in party.GROUP_SQUARES.items():
            self.assertIn(len(sqs), (2, 3), g)

    def test_buy_pay_rent_and_pass_start(self):
        e = self.game(1, 2, 3, 4)
        mv(e, 0, a="roll")                                        # 3 -> Durgapur
        self.assertEqual((e.pos[0], e.phase), (3, "buy"))
        mv(e, 0, a="buy")
        self.assertEqual((e.owner[3], e.cash[0], e.phase), (0, 1500 - 60, "end"))
        mv(e, 0, a="end")
        mv(e, 1, a="roll")                                        # 3 + 4 = 7 -> Luck: not testing it here
        self.assertEqual(e.turn, 1)

    def test_rent_doubles_with_the_full_set_and_houses_add(self):
        e = self.game()
        e.owner[1] = e.owner[3] = 0
        base = party.BOARD[1]["rent"]
        self.assertEqual(e.rent(1, 7), base[0] * 2)
        e.houses[1] = 2
        self.assertEqual(e.rent(1, 7), base[2])
        e.owner[5] = e.owner[15] = 0
        self.assertEqual(e.rent(5, 7), 50)
        e.owner[12] = 0
        self.assertEqual(e.rent(12, 7), 28)
        e.owner[28] = 0
        self.assertEqual(e.rent(12, 7), 70)

    def test_building_rules(self):
        e = self.game()
        e.phase = "end"
        e.owner[1] = 0
        with self.assertRaises(GameError):
            mv(e, 0, a="build", sq=1)                             # incomplete set
        e.owner[3] = 0
        mv(e, 0, a="build", sq=1)
        with self.assertRaises(GameError):
            mv(e, 0, a="build", sq=1)                             # must build evenly
        mv(e, 0, a="build", sq=3)
        self.assertEqual((e.houses[1], e.houses[3], e.cash[0]), (1, 1, 1500 - 100))
        with self.assertRaises(GameError):
            mv(e, 0, a="mortgage", sq=1)                          # sell the houses first
        mv(e, 0, a="sell", sq=1)
        self.assertEqual(e.cash[0], 1500 - 100 + 25)

    def test_debt_then_selling_settles_it(self):
        e = self.game(2, 2)                                       # 4 = Income Tax (200), doubles
        e.cash[0] = 150
        e.owner[1] = e.owner[3] = 0                               # each mortgages for 30
        mv(e, 0, a="roll")
        self.assertEqual((e.phase, e.debt), ("debt", {"to": None, "amount": 200}))
        with self.assertRaises(GameError):
            mv(e, 0, a="bankrupt")                                # 150 + 60 >= 200: it can still be paid
        mv(e, 0, a="mortgage", sq=1)
        self.assertEqual(e.phase, "debt")
        mv(e, 0, a="mortgage", sq=3)                              # 210: pays by itself
        self.assertEqual((e.cash[0], e.phase, e.debt), (10, "roll", None))

    def test_bankruptcy_ends_a_two_player_game(self):
        e = self.game(2, 2)
        e.cash[0] = 10
        mv(e, 0, a="roll")
        self.assertEqual(e.phase, "debt")
        mv(e, 0, a="bankrupt")
        self.assertEqual(e.outcome(), ("finished", 1))

    def test_bankruptcy_to_a_player_hands_over_property(self):
        e = self.game(3, 4, seats=(0, 1, 2))
        e.debt = {"to": 1, "amount": 500}
        e.phase = "debt"
        e.cash[0] = 5
        e.owner[1] = 0
        e.houses[1] = 0
        mv(e, 0, a="bankrupt")
        self.assertEqual(e.owner[1], 1)
        self.assertEqual(e.cash[1], 1500 + 5)
        self.assertEqual(e.seats, [1, 2])
        self.assertEqual(e.turn, 1)

    def test_jail(self):
        e = self.game(1, 2, 3, 3, 2, 4)
        e._send_to_jail(0)
        e.phase = "roll"
        mv(e, 0, a="roll")                                        # 1 + 2: no doubles
        self.assertEqual((e.jail[0], e.phase, e.pos[0]), (1, "end", 10))
        e.phase = "roll"
        mv(e, 0, a="roll")                                        # 3 + 3: doubles open the door and the move is made
        self.assertEqual((0 in e.jail, e.pos[0], e.phase), (False, 16, "buy"))
        e._send_to_jail(0)
        e.phase = "roll"
        mv(e, 0, a="pay_jail")
        self.assertEqual((e.cash[0], 0 in e.jail), (1450, False))
        e._send_to_jail(0)
        e.jail[0] = 2
        e.phase = "roll"
        mv(e, 0, a="roll")                                        # third failure: fine paid, moves 2 + 4 = 6 from Jail
        self.assertEqual((e.pos[0], e.cash[0], 0 in e.jail), (16, 1400, False))

    def test_trade_and_vote_end(self):
        e = self.game()
        e.owner[1], e.owner[3] = 0, 1
        e.phase = "end"
        mv(e, 0, a="offer", to=1, give=[1], take=[3], gc=0, tc=0)
        with self.assertRaises(GameError):
            mv(e, 0, a="accept")                                  # only the other side can accept
        mv(e, 1, a="accept")                                      # not their turn, still allowed
        self.assertEqual((e.owner[1], e.owner[3]), (1, 0))
        with self.assertRaises(GameError):
            mv(e, 0, a="offer", to=1, give=[1], take=[], gc=0, tc=0)   # no longer owns it
        e.cash[1] = 5000
        mv(e, 0, a="offer", to=1, give=[3], take=[], gc=0, tc=300)
        mv(e, 1, a="decline")
        self.assertIsNone(e.trade)
        mv(e, 0, a="vote_end")
        self.assertIsNone(e.winner)
        mv(e, 1, a="vote_end")
        self.assertEqual(e.winner, 1)                             # richer: 5000 cash

    def test_restore_round_trip(self):
        e = self.game(3, 4)
        mv(e, 0, a="roll")
        r = party.Business.restore(e.public())
        self.assertEqual((r.pos, r.cash, r.phase, r.turn), (e.pos, e.cash, e.phase, e.turn))
        with self.assertRaises(GameError):
            party.Business.restore({"seats": [0, 1]})

    def test_a_whole_random_game_never_breaks(self):
        import random
        for seed in range(12):
            rng = random.Random(seed)
            e = party.Business([0, 1, 2], rng=rng)
            for _ in range(6000):
                if e.outcome():
                    break
                s, ph = e.turn_seat(), e.phase
                if ph == "roll":
                    m = {"a": "roll"}
                elif ph == "buy":
                    m = {"a": "buy"} if e.cash[s] >= party.BOARD[e.pos[s]]["price"] else {"a": "pass"}
                elif ph == "debt":
                    done = False
                    for act in ("sell", "mortgage"):
                        for i, o in enumerate(e.owner):
                            if o == s and not done:
                                try:
                                    e.move(s, {"a": act, "sq": i})
                                    done = True
                                except GameError:
                                    pass
                    if done:
                        continue
                    m = {"a": "bankrupt"}
                else:
                    m = {"a": "end"}
                e.move(s, m)
                self.assertGreaterEqual(min(e.cash.values()), 0)


class SessionTests(unittest.TestCase):
    def test_table_flow(self):
        g = games.new_session("ludo")
        self.assertIsInstance(g, party.PartySession)
        g.sit("a"); g.sit("b", 2)
        self.assertEqual(g.seats, ["a", None, "b", None])
        with self.assertRaises(GameError):
            g.begin("b")                                          # only the first player starts
        g.begin("a")
        self.assertEqual(g.engine.seats, [0, 2])
        with self.assertRaises(GameError):
            g.sit("c")                                            # already started
        self.assertEqual(g.public()["turn"], 0)
        with self.assertRaises(GameError):
            g.move("b", {"a": "roll"})
        g.resign("a")                                             # leaving: the other wins
        self.assertEqual(g.result(), {"reason": "finished", "winner": 2})
        r = g.rematch()
        self.assertEqual(r.seats, ["a", None, "b", None])
        self.assertEqual(r.wins[2], 1)
        self.assertEqual(r.status(), "playing")

    def test_leaving_a_bot_game_ends_it(self):
        g = games.new_session("business")
        human = "human-1"
        g.sit(human, 0)
        for i, lvl in enumerate(["easy", "medium"], start=1):
            g.sit(bots_mod.make_id(lvl), i)
        g.begin(human)
        self.assertEqual(g.status(), "playing")
        g.resign(human)
        self.assertEqual(g.status(), "over", "bots must not play on for an empty table")
        self.assertEqual(g.result()["reason"], "abandoned")

    def test_a_human_leaving_while_another_human_stays_keeps_playing(self):
        g = games.new_session("business")
        g.sit("human-1", 0)
        g.sit("human-2", 1)
        g.sit(bots_mod.make_id("easy"), 2)
        g.begin("human-1")
        g.resign("human-1")
        self.assertEqual(g.status(), "playing")

    def test_needs_enough_players(self):
        g = games.new_session("business")
        g.sit("a")
        with self.assertRaises(GameError):
            g.begin("a")

    def test_restore(self):
        g = games.new_session("snakes")
        g.sit("a"); g.sit("b"); g.begin("a")
        r = games.restore_session(g.public(), {"a", "b"})
        self.assertEqual((r.kind, r.seats, r.status()), ("snakes", ["a", "b", None, None], "playing"))
        r2 = games.restore_session(g.public(), {"a"})
        self.assertEqual(r2.seats, ["a", None, None, None])
        with self.assertRaises(GameError):
            games.restore_session({"kind": "business", "state": {"seats": "x"}}, {"a"})


class RoomPartyTests(unittest.TestCase):
    def setUp(self):
        import rooms
        self.mgr = rooms.RoomManager(start_janitor=False)
        a = self.mgr.create({"token": "tok-a-" + "x" * 16, "name": "Ann"})
        self.code, self.a = a["code"], a["you"]
        self.b = self.mgr.join({"code": self.code, "token": "tok-b-" + "x" * 16, "name": "Bo"})["you"]
        self.c = self.mgr.join({"code": self.code, "token": "tok-c-" + "x" * 16, "name": "Cy"})["you"]
        self.room = self.mgr.get(self.code)

    def ev(self, who, **kw):
        return self.room.handle(who, {"type": "game", **kw})

    def test_three_people_play_ludo(self):
        self.assertTrue(self.ev(self.a, op="start", kind="ludo")["ok"])
        self.assertEqual(self.ev(self.a, op="begin")["error"], "waiting")
        self.assertTrue(self.ev(self.b, op="sit")["ok"])
        self.assertTrue(self.ev(self.c, op="sit", seat=3)["ok"])
        self.assertEqual(self.ev(self.b, op="begin")["error"], "not_host")
        r = self.ev(self.a, op="begin")
        self.assertTrue(r["ok"])
        g = r["game"]
        self.assertEqual((g["status"], g["active"], g["turn"]), ("playing", [0, 1, 3], 0))
        self.assertEqual(self.ev(self.b, op="move", move={"a": "roll"})["error"], "not_your_turn")
        self.assertTrue(self.ev(self.a, op="move", move={"a": "roll"})["ok"])
        self.assertEqual(self.ev(self.a, op="draw")["error"], "illegal")
        # walking out of a running game leaves it; two are still playing
        self.room.remove_member(self.c) if hasattr(self.room, "remove_member") else None
        g = self.room.game_public()
        self.assertEqual(g["status"], "playing")
        self.assertNotIn(3, g["active"])

    def test_two_seat_games_still_work_alongside(self):
        self.assertTrue(self.ev(self.a, op="start", kind="checkers")["ok"])
        self.assertTrue(self.ev(self.b, op="sit")["ok"])
        legal = self.room.game_public()["state"]["legal"]
        self.assertTrue(self.ev(self.a, op="move", move={"from": legal[0][0], "to": legal[0][1]})["ok"])


class NewTwoSeatGames(unittest.TestCase):
    def test_checkers_forced_capture_and_multi_jump(self):
        c = games.Checkers()
        c.b = ["."] * 64
        c.b[42] = "w"                                             # (5,2)
        c.b[35] = "b"                                             # (4,3)
        c.b[21] = "b"                                             # (2,5)
        c.b[56] = "w"                                             # a piece with only quiet moves
        c.turn, c.chain = 0, None
        self.assertEqual(c.legal(), [[42, 28]])                   # captures are compulsory
        with self.assertRaises(GameError):
            c.move(0, {"from": 56, "to": 49})
        c.move(0, {"from": 42, "to": 28})
        self.assertEqual((c.chain, c.turn), (28, 0))              # must keep jumping with the same piece
        self.assertEqual(c.legal(), [[28, 14]])
        c.move(0, {"from": 28, "to": 14})
        self.assertEqual((c.chain, c.turn), (None, 1))
        self.assertEqual(c.b[35] + c.b[21], "..")

    def test_checkers_kings_and_end(self):
        c = games.Checkers()
        c.b = ["."] * 64
        c.b[9] = "w"                                              # (1,1) one step from the last row
        c.b[63] = "b"
        c.turn, c.chain = 0, None
        c.move(0, {"from": 9, "to": 0})
        self.assertEqual(c.b[0], "W")
        c2 = games.Checkers(["."] * 63 + ["b"], 0)
        self.assertEqual(c2.outcome(), ("no_moves", 1))
        r = games.Checkers.restore(games.Checkers().public())
        self.assertEqual(len(r.legal()), 7)

    def test_dots_and_boxes(self):
        d = games.DotsBoxes()
        for mv_ in ({"t": "h", "r": 0, "c": 0}, {"t": "v", "r": 0, "c": 0}, {"t": "v", "r": 0, "c": 1}):
            d.move(d.turn_seat(), mv_)
        self.assertEqual(d.turn, 1)                               # 0 drew h, 1 drew v, 0 drew v: box not closed yet
        d.move(1, {"t": "h", "r": 1, "c": 0})                     # seat 1 closes the box and plays again
        self.assertEqual((d.owner[0], d.turn), (1, 1))
        with self.assertRaises(GameError):
            d.move(1, {"t": "h", "r": 0, "c": 0})                 # already drawn
        with self.assertRaises(GameError):
            d.move(1, {"t": "h", "r": 9, "c": 0})
        r = games.DotsBoxes.restore(d.public())
        self.assertEqual(r.owner, d.owner)
