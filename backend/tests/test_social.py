import json
import os
import random
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bots
import games
import rooms
import social
import words


def table(kind, n, **opts):
    g = social.new(kind)
    mids = [f"m{i}" for i in range(n)]
    g.nick = {m: f"Name{i}" for i, m in enumerate(mids)}
    for m in mids:
        g.sit(m)
    if opts:
        g.options("m0", opts)
    return g, mids


def expire(g):
    """Let the running phase end by the clock."""
    g.ends = time.time() - 1
    if hasattr(g, "hint_at"):
        g.hint_at = []
    return g.tick()


class WordTests(unittest.TestCase):
    def test_bank_and_generators(self):
        self.assertGreater(len(words.ALL), 600)
        self.assertGreaterEqual(len(words.AGENTS), 400)
        p = words.Picker(random.Random(1))
        seen = [p.combo() for _ in range(2000)] + [p.sentence() for _ in range(2000)]
        self.assertEqual(len(seen), len(set(words.normal(w) for w in seen)))

    def test_no_repeat_until_used_up(self):
        p = words.Picker(random.Random(2))
        first = [p.one(("a1", "b2", "c3")) for _ in range(3)]
        self.assertEqual(sorted(first), ["a1", "b2", "c3"])
        self.assertIn(p.one(("a1", "b2", "c3")), first)
        self.assertEqual(len(p.many(("x", "y"), 5)), 2)

    def test_matching(self):
        self.assertEqual(words.normal("The Lion-King!"), words.normal("lion king"))
        self.assertTrue(words.close("elefant", "elephant"))
        self.assertFalse(words.close("cat", "car"))
        self.assertNotEqual(words.normal("কি"), words.normal("কা"))
        self.assertEqual(words.custom_list("one, two\none;<b>x"), ["one", "two", "b x"])


class DrawTests(unittest.TestCase):
    def play(self, n=3, **o):
        g, m = table("draw", n, **o)
        g.begin("m0")
        actor = g.seats[g.actor]
        return g, actor, [x for x in m if x != actor]

    def test_secret_word(self):
        g, actor, others = self.play()
        self.assertEqual(len(g.view(actor)["state"]["choices"]), 3)
        self.assertIsNone(g.view(others[0])["state"]["choices"])
        g.move(actor, {"a": "pick", "i": 1})
        self.assertEqual(g.view(actor)["state"]["word"], g.word)
        for who in (others[0], None, "stranger"):
            self.assertNotIn(json.dumps(g.word), json.dumps(g.view(who, full=True)))

    def test_guessing_scoring_and_turns(self):
        g, actor, (a, b) = self.play(rounds=1)
        g.move(actor, {"a": "pick", "i": 0})
        with self.assertRaises(games.GameError):
            g.move(actor, {"a": "guess", "text": g.word})
        g.move(a, {"a": "guess", "text": "surely not this"})
        g.move(a, {"a": "guess", "text": "  " + g.word.upper() + "! "})
        self.assertNotIn(g.word.upper(), json.dumps(g.view(b)))
        g.move(a, {"a": "guess", "text": "psst " + g.word})
        self.assertNotIn("psst", json.dumps(g.view(b)))
        self.assertIn("psst", json.dumps(g.view(actor)))
        g.move(b, {"a": "guess", "text": g.word})
        self.assertEqual(g.phase, "reveal")
        self.assertGreater(g.score[g.seat_of(a)], g.score[g.seat_of(b)] - 1)
        self.assertEqual(g.score[g.seat_of(actor)], 200)
        for _ in range(2):
            expire(g); expire(g); expire(g)
        expire(g)
        self.assertEqual(g.status(), "over")
        self.assertTrue(g.result()["winners"])

    def test_close_guess_is_private(self):
        g, actor, (a, b) = self.play()
        g.perform("elephant")
        g.move(a, {"a": "guess", "text": "elephent"})
        kinds = lambda who: [e["k"] for e in g.view(who)["state"]["feed"]]
        self.assertEqual(kinds(a), ["say", "close"])
        self.assertEqual(kinds(b), ["say"])

    def test_hints_never_show_everything(self):
        g, actor, _ = self.play()
        g.perform("cat")
        for _ in range(10):
            g.hint_at = [time.time() - 1]; g.tick()
        self.assertGreaterEqual(g.view(None)["state"]["mask"].count(""), 1)

    def test_drawing(self):
        g, actor, (a, b) = self.play()
        self.assertIsNone(g.draw(actor, {"o": "new", "c": "#000000", "s": 5, "p": [1, 2]}))
        g.move(actor, {"a": "pick", "i": 0})
        self.assertIsNone(g.draw(a, {"o": "new", "c": "#000000", "s": 5, "p": [1, 2]}))
        for bad in ({"o": "new", "c": "red", "s": 5, "p": [1, 2]}, {"o": "new", "c": "#000000", "s": 5, "p": [1]}, {"o": "new", "c": "#000000", "s": 5, "p": ["x", 2]}, {"o": "zz"}, {}):
            self.assertIsNone(g.draw(actor, bad))
        self.assertTrue(g.draw(actor, {"o": "new", "c": "#000000", "s": 5, "p": [1, 2]}))
        g.draw(actor, {"o": "add", "p": [3, 4]})
        g.draw(actor, {"o": "fill", "c": "#ff0000", "p": [9, 9]})
        self.assertNotIn("ink", g.view(b)["state"])
        self.assertEqual(g.view(b, full=True)["state"]["ink"], [{"c": "#000000", "s": 5, "p": [1, 2, 3, 4]}, {"f": [9, 9], "c": "#ff0000"}])
        g.draw(actor, {"o": "undo"}); self.assertEqual(len(g.ink), 1)
        g.draw(actor, {"o": "clear"}); self.assertEqual(g.ink, [])

    def test_leaving_and_joining_late(self):
        g, actor, (a, b) = self.play()
        g.move(actor, {"a": "pick", "i": 0})
        g.sit("late")
        g.resign(actor)
        self.assertEqual(g.phase, "reveal")
        expire(g)
        self.assertEqual(g.phase, "pick")
        g.resign(a); g.resign(b)
        self.assertEqual(g.status(), "over")

    def test_options(self):
        g, m = table("draw", 2)
        g.options("m0", {"rounds": 5, "words": "own", "custom": "alpha, beta, gamma"})
        with self.assertRaises(games.GameError):
            g.options("m1", {"rounds": 1})
        with self.assertRaises(games.GameError):
            g.options("m0", {"rounds": 99})
        self.assertNotIn("customText", g.view("m1"))
        g.begin("m0")
        self.assertEqual(sorted(g.choices), ["alpha", "beta", "gamma"])


class CharadesTests(unittest.TestCase):
    def test_round(self):
        g, m = table("charades", 3, words="hindi")
        g.begin("m0")
        actor = g.seats[g.actor]
        a, b = [x for x in m if x != actor]
        g.move(actor, {"a": "pick", "i": 0})
        self.assertIn(g.word, words.FILMS_HINDI)
        self.assertEqual(g.view(a)["state"]["category"], "Hindi films")
        g.move(actor, {"a": "emoji", "e": "🐘🎬"})
        g.move(actor, {"a": "sign", "s": "sounds"})
        for bad in ("abc", "🐘 a", "12", "শোলে"):
            with self.assertRaises(games.GameError):
                g.move(actor, {"a": "emoji", "e": bad})
        with self.assertRaises(games.GameError):
            g.move(a, {"a": "emoji", "e": "🐘"})
        self.assertEqual(len(g.view(b)["state"]["clues"]), 2)
        g.move(actor, {"a": "award", "seat": g.seat_of(a)})
        self.assertGreater(g.score[g.seat_of(a)], 0)
        with self.assertRaises(games.GameError):
            g.move(actor, {"a": "award", "seat": g.actor})


class PhoneTests(unittest.TestCase):
    def test_whole_game(self):
        g, m = table("phone", 4)
        g.begin("m0")
        for step in range(4):
            for who in m:
                t = g.view(who, full=True)["state"]["task"]
                self.assertNotIn("name", t.get("from", {}))
                if step % 2 == 0:
                    if step:
                        self.assertIn("ink", t["from"])
                        self.assertNotIn("ink", g.view(who)["state"]["task"]["from"])
                    g.move(who, {"a": "write", "step": step, "text": f"{who} at {step}"})
                else:
                    self.assertIn("text", t["from"])
                    g.move(who, {"a": "sketch", "step": step, "ink": [{"c": "#112233", "s": 4, "p": [1, 1, 2, 2]}]})
        self.assertEqual(g.phase, "show")
        for b in g.books:                                                       # everybody worked once on every book
            self.assertEqual(len({p["seat"] for p in b}), 4)
        self.assertEqual(len(g.view("m2")["state"]["pages"]), 1)
        with self.assertRaises(games.GameError):
            g.move("m1", {"a": "turn_page"})
        for _ in range(16):
            g.move("m0", {"a": "turn_page"})
        self.assertEqual(g.status(), "over")
        self.assertEqual(len(g.view("m3", full=True, ask=2)["state"]["pages"]), 4)

    def test_clock_and_leaving(self):
        g, m = table("phone", 3)
        g.begin("m0")
        g.move("m0", {"a": "write", "step": 0, "text": "hello"})
        g.move("m0", {"a": "edit"})
        expire(g)
        self.assertEqual(g.step, 1)
        g.resign("m1")
        with self.assertRaises(games.GameError):
            g.move("m2", {"a": "sketch", "step": 1, "ink": [{"c": "blue", "s": 1, "p": [1, 1]}]})
        expire(g); expire(g)
        self.assertEqual(g.phase, "show")


class LastCardTests(unittest.TestCase):
    def test_hands_are_private(self):
        g, m = table("lastcard", 3)
        g.begin("m0")
        self.assertEqual(len(g.view("m1")["state"]["hand"]), 7)
        self.assertEqual(g.view(None)["state"]["hand"], [])
        mine = {c["id"] for c in g.view("m1")["state"]["hand"]}
        self.assertFalse(mine & {c["id"] for c in g.view("m2")["state"]["hand"]})

    def rig(self, g, hands, top, color, turn=0, d=1):
        ids = iter(range(1000, 2000))
        mk = lambda c, v: {"id": next(ids), "c": c, "v": v}
        g.hands = {s: [mk(*x) for x in h] for s, h in enumerate(hands)}
        g.pile, g.color, g.turn, g.dir, g.drawn = [mk(*top)], color, turn, d, None

    def test_actions(self):
        g, m = table("lastcard", 3); g.begin("m0")
        self.rig(g, [[("r", "skip"), ("r", "1"), ("g", "2")], [("b", "1")] * 3, [("r", "rev"), ("b", "5"), ("b", "6")]], ("r", "5"), "r")
        g.move("m0", {"a": "play", "card": g.hands[0][0]["id"]})
        self.assertEqual(g.turn, 2)
        g.move("m2", {"a": "play", "card": g.hands[2][0]["id"]})
        self.assertEqual((g.turn, g.dir), (1, -1))
        with self.assertRaises(games.GameError):
            g.move("m0", {"a": "draw"})

    def test_draw_two_and_stacking(self):
        for stack in (False, True):
            g, m = table("lastcard", 3, stack=stack); g.begin("m0")
            self.rig(g, [[("r", "+2"), ("r", "1"), ("g", "2")], [("b", "+2"), ("b", "1"), ("b", "2")], [("y", "1")] * 3], ("r", "5"), "r")
            g.move("m0", {"a": "play", "card": g.hands[0][0]["id"]})
            if stack:
                self.assertEqual((g.turn, g.owed, len(g.legal(1))), (1, 2, 1))
                g.move("m1", {"a": "play", "card": g.legal(1)[0]})
                g.move("m2", {"a": "draw"})
                self.assertEqual((len(g.hands[2]), g.owed, g.turn), (7, 0, 0))
            else:
                self.assertEqual((g.turn, len(g.hands[1])), (2, 5))

    def test_wild_four_only_without_colour_and_needs_a_colour(self):
        g, m = table("lastcard", 2); g.begin("m0")
        self.rig(g, [[("w", "+4"), ("r", "1"), ("g", "1")], [("b", "1")] * 3], ("r", "5"), "r")
        self.assertNotIn(g.hands[0][0]["id"], g.legal(0))
        g.color = "y"; g.pile[-1]["c"] = "y"
        self.assertIn(g.hands[0][0]["id"], g.legal(0))
        with self.assertRaises(games.GameError):
            g.move("m0", {"a": "play", "card": g.hands[0][0]["id"]})
        g.move("m0", {"a": "play", "card": g.hands[0][0]["id"], "color": "b"})
        self.assertEqual((g.color, len(g.hands[1]), g.turn), ("b", 7, 0))

    def test_calling_and_catching(self):
        g, m = table("lastcard", 3); g.begin("m0")
        self.rig(g, [[("r", "1"), ("r", "2")], [("r", "3")] * 3, [("r", "4")] * 3], ("r", "5"), "r")
        g.move("m0", {"a": "play", "card": g.hands[0][0]["id"]})
        g.move("m2", {"a": "catch"})
        self.assertEqual(len(g.hands[0]), 3)
        self.rig(g, [[("r", "1"), ("r", "2")], [("r", "3")] * 3, [("r", "4")] * 3], ("r", "5"), "r")
        g.called.clear()
        g.move("m0", {"a": "call"})
        g.move("m0", {"a": "play", "card": g.hands[0][0]["id"]})
        with self.assertRaises(games.GameError):
            g.move("m2", {"a": "catch"})
        g.go(0)
        g.move("m0", {"a": "play", "card": g.hands[0][0]["id"]})
        self.assertEqual(g.result()["winner"], 0)
        self.assertEqual(g.view("m0")["wins"][0], 1)

    def test_bots_play_whole_games_and_no_card_is_lost(self):
        rng = random.Random(5)
        for trial in range(25):
            g = social.new("lastcard")
            n = rng.randint(2, 8)
            for i in range(n):
                g.sit(bots.make_id(rng.choice(bots.LEVELS)))
            g.opts["stack"] = bool(trial % 2)
            g.start()
            for step in range(6000):
                if g.status() != "playing":
                    break
                if rng.random() < 0.02:
                    expire(g)
                elif rng.random() < 0.002 and len(g.hands) > 2:
                    g.leaving(g.taken()[0]); s = g.taken()[0]; g.seats[s] = None; g.left(s)
                else:
                    bots.step(g, rng)
                ids = [c["id"] for h in g.hands.values() for c in h] + [c["id"] for c in g.pile + g.stock]
                self.assertEqual(sorted(ids), list(range(108)))
            self.assertEqual(g.status(), "over")


class AgentsTests(unittest.TestCase):
    def start(self):
        g, m = table("agents", 4)
        g.begin("m0")
        return g

    def test_secret_key_and_play(self):
        g = self.start()
        self.assertEqual(sorted(c["k"] for c in g.cards), [0] * (9 if g.now == 0 else 8) + [1] * (9 if g.now == 1 else 8) + [2] * 7 + [3])
        lead, t = g.lead[g.now], g.now
        guesser = next(s for s in g.side(t) if s != lead)
        self.assertTrue(all(c["k"] is None for c in g.view(f"m{guesser}")["state"]["cards"]))
        self.assertTrue(all(c["k"] is not None for c in g.view(f"m{lead}")["state"]["cards"]))
        for bad in ({"word": "two words", "n": 1}, {"word": g.cards[0]["w"], "n": 1}, {"word": "zzz", "n": 12}):
            with self.assertRaises(games.GameError):
                g.move(f"m{lead}", {"a": "clue", **bad})
        g.move(f"m{lead}", {"a": "clue", "word": "zzxq", "n": 1})
        mine = [i for i, c in enumerate(g.cards) if c["k"] == t]
        with self.assertRaises(games.GameError):
            g.move(f"m{lead}", {"a": "open", "i": mine[0]})
        g.move(f"m{guesser}", {"a": "mark", "i": mine[0]})
        g.move(f"m{guesser}", {"a": "open", "i": mine[0]})
        self.assertEqual(g.now, t)
        g.move(f"m{guesser}", {"a": "open", "i": mine[1]})                          # number + 1 guesses, then the other team
        self.assertEqual(g.now, 1 - t)

    def test_assassin(self):
        g = self.start(); t = g.now
        g.move(f"m{g.lead[t]}", {"a": "clue", "word": "zzxq", "n": 0})
        s = next(x for x in g.side(t) if x != g.lead[t])
        g.move(f"m{s}", {"a": "open", "i": next(i for i, c in enumerate(g.cards) if c["k"] == 3)})
        self.assertEqual(g.result()["winners"], g.side(1 - t))
        g2 = g.rematch()
        self.assertEqual(g2.status(), "playing")
        self.assertNotEqual(g2.lead, g.lead)

    def test_teams(self):
        g, m = table("agents", 5)
        g.move("m0", {"a": "team", "t": 1, "lead": True})
        self.assertEqual(g.lead[1], 0)
        self.assertIsNotNone(g.lead[0])
        g.move("m0", {"a": "mix"})
        self.assertTrue(all(len(g.side(t)) >= 2 for t in (0, 1)))
        for x in m[:4]:
            g.move(x, {"a": "team", "t": 0})
        with self.assertRaises(games.GameError):
            g.begin("m0")


class ImposterTests(unittest.TestCase):
    def test_round(self):
        g, m = table("imposter", 4, rounds=1, laps=1)
        g.begin("m0")
        fake = f"m{g.fake}"
        self.assertNotIn(json.dumps(g.word), json.dumps(g.view(fake)))
        self.assertIsNone(g.view(None)["state"]["word"])
        self.assertNotIn('"fake": %d' % g.fake, json.dumps(g.view(m[(g.fake + 1) % 4])))
        while g.phase == "clue":
            s = g.queue[0]
            if s != g.fake:
                with self.assertRaises(games.GameError):
                    g.move(f"m{s}", {"a": "clue", "text": "a " + g.word})
            g.move(f"m{s}", {"a": "clue", "text": "zzz"})
        for x in m:
            g.move(x, {"a": "vote", "seat": g.fake if x != fake else (g.fake + 1) % 4})
        self.assertEqual(g.phase, "steal")
        g.move(fake, {"a": "steal", "text": "qqqqqqqqqqqq"})
        self.assertEqual(g.end["how"], "caught")
        expire(g)
        self.assertEqual(g.status(), "over")
        self.assertEqual(len(g.result()["winners"]), 3)

    def test_leaving_and_ties(self):
        g, m = table("imposter", 5, rounds=3, laps=1)
        g.begin("m0")
        while g.phase == "clue":
            expire(g)
        expire(g)
        self.assertEqual(g.end["how"], "escaped")
        expire(g)
        g.resign(f"m{g.fake}")
        self.assertEqual(g.end["how"], "left")


class FuzzTests(unittest.TestCase):
    def test_rubbish_never_breaks_a_session(self):
        rng = random.Random(9)
        junk = [None, True, -1, 0, 1, 3, 99, 1.5, "", "x", "cat", [], {}, [1, 2], "🐘"]
        acts = ["pick", "guess", "skip", "emoji", "sign", "wipe", "award", "write", "sketch", "edit", "idea", "turn_page", "play", "draw", "pass", "call", "catch", "team", "mix", "clue", "mark", "open", "stop",
                "vote", "steal", "next", "__init__", "nope"]
        for kind in social.ENGINES:
            for _ in range(12):
                g, m = table(kind, 5)
                for _ in range(300):
                    r = rng.random()
                    try:
                        if r < 0.03:
                            g.begin("m0")
                        elif r < 0.08:
                            expire(g)
                        elif r < 0.085:
                            g.resign(rng.choice(m))
                        else:
                            mv = {k: rng.choice(junk) for k in ("i", "text", "e", "s", "seat", "step", "ink", "card", "color", "t", "lead", "word", "n", "back")}
                            g.move(rng.choice(m), rng.choice([{**mv, "a": rng.choice(acts)}, rng.choice(junk)]))
                    except games.GameError:
                        pass
                    for who in m + [None]:
                        json.dumps(g.view(who, full=True, ask=rng.choice(junk)))
                if g.status() == "over":
                    g.rematch()


class RoomTests(unittest.TestCase):
    def setUp(self):
        self.mgr = rooms.RoomManager(start_janitor=False)
        self.tokens = [c * 20 for c in "abc"]
        snap = self.mgr.create({"token": self.tokens[0], "name": "Ann"})
        self.code = snap["code"]
        for t, n in zip(self.tokens[1:], ("Bob", "Cy")):
            self.mgr.join({"code": self.code, "token": t, "name": n})
        self.room = self.mgr.get(self.code)
        self.q = [self.room.attach(rooms.mid_for(t)) for t in self.tokens]

    def ev(self, i, type_, **kw):
        return self.mgr.event({"code": self.code, "token": self.tokens[i], "type": type_, **kw})

    def drain(self, i, name):
        out = []
        while not self.q[i].empty():
            e = self.q[i].get_nowait()
            if e and e[0] == name:
                out.append(e[1])
        return out

    def test_every_member_gets_their_own_view_and_the_clock_runs(self):
        self.assertTrue(self.ev(0, "game", op="start", kind="draw")["ok"])
        self.ev(1, "game", op="sit")
        self.assertFalse(self.ev(0, "game", op="bot_add", level="easy")["ok"])
        self.assertTrue(self.ev(0, "game", op="begin")["ok"])
        g = self.room.game
        actor = 0 if g.actor == 0 else 1
        views = [self.drain(i, "game")[-1]["game"] for i in range(3)]
        self.assertIsNotNone(views[actor]["state"]["choices"])
        self.assertIsNone(views[1 - actor]["state"]["choices"])
        self.assertIsNone(views[2]["state"]["choices"])
        self.assertEqual(views[2]["names"][:2], ["Ann", "Bob"])
        with self.room.lock:
            g.ends = time.time() + 0.05
            self.room._schedule_clock()
        end = time.time() + 3
        while g.phase == "pick" and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(g.phase, "play")
        self.drain(0, "x"); self.drain(1, "x"); self.drain(2, "x")
        self.assertTrue(self.ev(actor, "gdraw", ops=[{"o": "new", "c": "#000000", "s": 4, "p": [5, 5]}])["ok"])
        self.assertFalse(self.ev(2, "gdraw", ops=[{"o": "clear"}])["ok"])
        self.assertEqual(self.drain(2, "gdraw")[0]["ops"][0]["p"], [5, 5])
        self.assertEqual(self.drain(actor, "gdraw"), [])
        self.assertEqual(len(self.ev(2, "game", op="peek")["game"]["state"]["ink"]), 1)
        self.assertNotIn(json.dumps(g.word), json.dumps(self.mgr.join({"code": self.code, "token": "d" * 20, "name": "Di"})["game"]))
        self.ev(actor, "game", op="resign")
        self.assertEqual(g.status(), "over")

    def test_restart_does_not_bring_back_half_a_secret_game(self):
        pub = social.new("lastcard").view(None)
        snap = self.mgr.join({"code": "ZZZZZ2", "token": "e" * 20, "name": "E", "rejoin": {"game": pub}})
        self.assertIsNone(snap["game"])


if __name__ == "__main__":
    unittest.main()
