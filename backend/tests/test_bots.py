import random
import unittest

import bots
import games


def bot_session(kind, levels):
    """A started session where bot i plays at levels[i]."""
    g = games.new_session(kind)
    mids = [bots.make_id(lv) for lv in levels]
    for seat, mid in enumerate(mids):
        g.sit(mid, seat)
    if kind in games.PARTY_KINDS:
        g.begin(mids[0])
    return g


def run(g, max_steps, rng=None):
    """Let the bots play until the game ends or the step budget runs out. Returns steps taken."""
    rng = rng or random.Random(1)
    for step in range(max_steps):
        if g.status() == "over":
            return step
        if not bots.step(g, rng):
            return step
    return max_steps


class BotIdentity(unittest.TestCase):
    def test_ids_round_trip(self):
        for lv in bots.LEVELS:
            mid = bots.make_id(lv)
            self.assertTrue(bots.is_bot(mid))
            self.assertEqual(bots.level_of(mid), lv)
            self.assertEqual(bots.display_name(mid), f"{lv.capitalize()} bot")

    def test_humans_are_not_bots(self):
        self.assertFalse(bots.is_bot("3f9a2c1b"))
        self.assertIsNone(bots.level_of("3f9a2c1b"))
        self.assertIsNone(bots.level_of("bot:expert:abc"))

    def test_unknown_level_rejected(self):
        with self.assertRaises(ValueError):
            bots.make_id("expert")


class TwoSeatBotGames(unittest.TestCase):
    def test_every_two_seat_game_plays_out_without_errors(self):
        for kind in games.KINDS:
            with self.subTest(kind=kind):
                g = bot_session(kind, ["easy", "medium"])
                budget = 300 if kind == "chess" else 800
                steps = run(g, budget)
                self.assertGreater(steps, 0, "the first bot move should be legal")
                if g.status() != "over":
                    # Not finished within the budget is fine; a stall with no legal move is not.
                    self.assertTrue(bots._legal(kind, g.engine, g.engine.turn_seat()) or g.status() == "over")

    def test_hard_tictactoe_never_loses_to_random(self):
        losses = 0
        for game in range(10):
            hard_seat = game % 2
            levels = ["easy", "easy"]
            levels[hard_seat] = "hard"
            g = bot_session("tictactoe", levels)
            run(g, 20, random.Random(game))
            result = g.result()
            if result and result["winner"] is not None and result["winner"] != hard_seat:
                losses += 1
        self.assertEqual(losses, 0)

    def test_hard_connect4_beats_random_most_of_the_time(self):
        wins = 0
        for game in range(4):
            hard_seat = game % 2
            levels = ["easy", "easy"]
            levels[hard_seat] = "hard"
            g = bot_session("connect4", levels)
            run(g, 60, random.Random(100 + game))
            result = g.result()
            if result and result["winner"] == hard_seat:
                wins += 1
        self.assertGreaterEqual(wins, 3)


class PartyBotGames(unittest.TestCase):
    def test_ludo_bots_finish_a_game(self):
        g = bot_session("ludo", ["easy", "medium", "hard"])
        steps = run(g, 4000)
        self.assertEqual(g.status(), "over", f"Ludo did not finish in {steps} steps")

    def test_snakes_bots_finish_a_game(self):
        g = bot_session("snakes", ["easy", "medium"])
        steps = run(g, 4000)
        self.assertEqual(g.status(), "over", f"Snakes and Ladders did not finish in {steps} steps")

    def test_business_bots_play_without_errors(self):
        g = bot_session("business", ["easy", "medium", "hard"])
        steps = run(g, 2500)
        self.assertGreater(steps, 200, "Business should keep moving for a while")


class Restore(unittest.TestCase):
    def test_bot_seats_survive_restore(self):
        g = bot_session("connect4", ["easy", "medium"])
        pub = g.public({})
        back = games.restore_session(pub, set())
        self.assertEqual(back.seats, g.seats)
        self.assertTrue(all(bots.is_bot(s) for s in back.seats))


class RoomBots(unittest.TestCase):
    """Bots as the room sees them: adding and removing seats, names, moving on their turn, and cleanup."""

    def setUp(self):
        import rooms
        self.rooms = rooms
        self.mgr = rooms.RoomManager(start_janitor=False)
        a = self.mgr.create({"token": "tok-a-" + "x" * 16, "name": "Ann"})
        self.code, self.a = a["code"], a["you"]
        self.room = self.mgr.get(self.code)

    def tearDown(self):
        if self.room._bot_timer is not None:
            self.room._bot_timer.cancel()

    def ev(self, who, **kw):
        return self.room.handle(who, {"type": "game", **kw})

    def test_bot_fills_empty_seat_and_plays_its_turn(self):
        self.assertTrue(self.ev(self.a, op="start", kind="tictactoe")["ok"])
        r = self.ev(self.a, op="bot_add", level="medium")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["game"]["status"], "playing")
        bot_mid = r["game"]["seats"][1]
        self.assertTrue(bots.is_bot(bot_mid))
        self.assertEqual(r["game"]["names"][1], "Medium bot")
        self.assertTrue(self.ev(self.a, op="move", move=4)["ok"])
        self.room._bot_tick()                   # what the timer would do after its delay
        self.assertEqual(self.room.game.moves, 2)

    def test_bot_errors(self):
        self.assertTrue(self.ev(self.a, op="start", kind="connect4")["ok"])
        self.assertEqual(self.ev(self.a, op="bot_add", level="expert")["error"], "bad_level")
        self.ev(self.a, op="bot_add", level="easy")
        self.assertEqual(self.ev(self.a, op="bot_add", level="easy")["error"], "busy")  # game is now playing
        bot_mid = self.room.game.seats[1]
        self.assertEqual(self.ev(self.a, op="bot_remove", mid=bot_mid)["error"], "busy")

    def test_bot_can_be_removed_before_the_game_starts(self):
        self.assertTrue(self.ev(self.a, op="start", kind="ludo")["ok"])      # party games wait for the host to begin
        self.assertTrue(self.ev(self.a, op="bot_add", level="hard", seat=1)["ok"])
        self.assertTrue(self.ev(self.a, op="bot_remove", mid=self.room.game.seats[1])["ok"])
        self.assertEqual(self.room.game.seats[1], None)

    def test_game_closes_when_only_bots_are_left(self):
        self.assertTrue(self.ev(self.a, op="start", kind="tictactoe")["ok"])
        self.ev(self.a, op="bot_add", level="easy")
        self.room._game_member_left(self.a)
        self.assertIsNone(self.room.game)


if __name__ == "__main__":
    unittest.main()
