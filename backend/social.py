"""Party games for a whole room: Draw and Guess, Sketch Phone, Last Card, Word Agents, Dumb Charades and Imposter.

They differ from the board games in games.py and party.py in two ways:

  secrets   a hidden word, a hand of cards or somebody's drawing must not reach the other browsers at all. So these
            sessions have view(mid): what one member may see. rooms.py sends every member their own view.
  time      rounds end by the clock. due() says when the session wants to be woken, tick() does what is due.

Everything a player does arrives as move(mid, {"a": ...}). The server is the referee, as everywhere else.
Words come from words.py; `picker` belongs to the room, so words do not repeat from one game to the next.
"""
import random
import re
import secrets
import time

import bots as bots_mod
import words as W
from games import GameError

TITLES = {"draw": "Draw and Guess", "phone": "Sketch Phone", "lastcard": "Last Card", "agents": "Word Agents", "charades": "Dumb Charades", "imposter": "Imposter"}
_rng = random.SystemRandom()

WIDTH, HEIGHT = 800, 600                     # the drawing sheet; browsers scale it
MAX_NUMBERS = 36000                          # coordinates in one drawing
COLOR_RE = re.compile(r"^#[0-9a-f]{6}$")


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", value)).strip()[:limit]


def _is_int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _points(p, limit):
    """[x, y, x, y, ...] inside the sheet, or None."""
    if not isinstance(p, list) or len(p) < 2 or len(p) % 2 or len(p) > limit:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and -200 <= v <= 1000 for v in p):
        return None
    return [round(v) for v in p]


def clean_drawing(raw):
    """A finished drawing sent in one piece: strokes {c, s, p} and fills {f: [x, y], c}."""
    if not isinstance(raw, list) or len(raw) > 3000:
        raise GameError("bad_drawing", "That drawing could not be read.")
    out, total = [], 0
    for st in raw:
        if not isinstance(st, dict) or not isinstance(st.get("c"), str) or not COLOR_RE.match(st["c"]):
            raise GameError("bad_drawing", "That drawing could not be read.")
        if "f" in st:
            p = _points(st["f"], 2)
            if p:
                out.append({"f": p, "c": st["c"]})
            continue
        p = _points(st.get("p"), MAX_NUMBERS)
        if not p or not _is_int(st.get("s"), 1, 80):
            raise GameError("bad_drawing", "That drawing could not be read.")
        total += len(p)
        if total > MAX_NUMBERS:
            break
        out.append({"c": st["c"], "s": st["s"], "p": p})
    return out


# --------------------------------------------------------------------------- #
#  What all of them share: seats, options, the clock
# --------------------------------------------------------------------------- #
class Social:
    social = True
    KIND, MIN, MAX = "", 2, 12
    BOTS = False                              # can computer players sit down?
    LATE = False                              # can people join a running game?
    OPTS = {}                                 # name -> (default, allowed values)
    CUSTOM = False                            # own words?

    def __init__(self, picker=None):
        self.kind = self.KIND
        self.picker = picker or W.Picker()
        self.seats = [None] * self.MAX
        self.nick = {}                        # member id -> name, kept up to date by rooms.py
        self.id = secrets.token_hex(4)
        self.rev = self.moves = 0
        self.wins = {}                        # member id -> games won in this room
        self.opts = {k: v[0] for k, v in self.OPTS.items()}
        self.custom = []
        self.phase = None                     # None: people are still sitting down
        self.ends = None                      # when the phase ends (seconds), or None
        self.span = 0
        self.outcome = None                   # {"reason", "winners": [seats]}
        self.setup()

    def setup(self):
        pass

    # -- seats
    def taken(self):
        return [i for i, m in enumerate(self.seats) if m is not None]

    def seat_of(self, mid):
        return self.seats.index(mid) if mid is not None and mid in self.seats else None

    def host_seat(self):
        t = self.taken()
        people = [s for s in t if not bots_mod.is_bot(self.seats[s])]
        return (people or t or [None])[0]

    def who(self, seat):
        mid = self.seats[seat]
        return self.nick.get(mid) or "Player"

    def sit(self, mid, seat=None):
        if self.seat_of(mid) is not None:
            raise GameError("already_seated", "You are already playing.")
        if self.phase == "over" or (self.phase is not None and not self.LATE):
            raise GameError("started", "This game has started. You can join the next one.")
        if bots_mod.is_bot(mid) and not self.BOTS:
            raise GameError("no_bots", "This game needs real people.")
        if not (_is_int(seat, 0, self.MAX - 1) and self.seats[seat] is None):
            seat = next((i for i, m in enumerate(self.seats) if m is None), None)
        if seat is None:
            raise GameError("seat_taken", "The table is full.")
        self.seats[seat] = mid
        self.joined(seat)
        self.rev += 1
        return seat

    def joined(self, seat):
        pass

    def stand(self, mid):
        s = self.seat_of(mid)
        if s is None:
            return
        self.seats[s] = None
        self.rev += 1

    def options(self, mid, opts):
        if self.phase is not None or self.seat_of(mid) != self.host_seat():
            raise GameError("not_host", "Only the first player can change this, before the game starts.")
        if not isinstance(opts, dict):
            raise GameError("illegal", "Unknown option.")
        for k, v in opts.items():
            if k == "custom" and self.CUSTOM:
                self.custom = W.custom_list(v)
            elif k in self.OPTS and any(v == x and type(v) is type(x) for x in self.OPTS[k][1]):
                self.opts[k] = v
            else:
                raise GameError("illegal", "Unknown option.")
        self.rev += 1

    # -- running
    def begin(self, mid):
        if self.phase is not None:
            raise GameError("started", "The game has already started.")
        if self.seat_of(mid) != self.host_seat():
            raise GameError("not_host", "Only the first player can start the game.")
        if len(self.taken()) < self.MIN:
            raise GameError("waiting", f"At least {self.MIN} players are needed.")
        self.start()
        self.rev += 1

    def start(self):
        raise NotImplementedError

    def set_phase(self, phase, seconds=None):
        self.phase = phase
        self.span = seconds or 0
        self.ends = time.time() + seconds if seconds else None

    def due(self):
        return self.ends if self.phase not in (None, "over") else None

    def tick(self, now=None):
        """Do what the clock asks for. True when something changed."""
        now = now or time.time()
        if self.phase in (None, "over") or self.ends is None or now < self.ends:
            return False
        self.timeout()
        self.rev += 1
        return True

    def timeout(self):
        pass

    def finish(self, winners, reason="score"):
        self.phase, self.ends = "over", None
        self.outcome = {"reason": reason, "winners": list(winners)}
        for s in winners:
            if self.seats[s] is not None:
                self.wins[self.seats[s]] = self.wins.get(self.seats[s], 0) + 1

    def status(self):
        return "waiting" if self.phase is None else "over" if self.phase == "over" else "playing"

    def result(self):
        if not self.outcome:
            return None
        w = self.outcome["winners"]
        return {"reason": self.outcome["reason"], "winner": w[0] if len(w) == 1 else None, "winners": w}

    def move(self, mid, mv):
        seat = self.seat_of(mid)
        if seat is None:
            raise GameError("not_seated", "Join the game first.")
        if not isinstance(mv, dict) or not isinstance(mv.get("a"), str):
            raise GameError("illegal", "Unknown move.")
        if self.phase == "over" and mv["a"] != "turn_page":
            raise GameError("over", "This game is over.")
        if self.phase is None and mv["a"] not in ("team", "mix"):
            raise GameError("waiting", "The game has not started.")
        fn = getattr(self, "do_" + mv["a"], None) if re.match(r"^[a-z_]{2,12}$", mv["a"]) else None
        if fn is None:
            raise GameError("illegal", "Unknown move.")
        fn(seat, mv)
        self.moves += 1
        self.rev += 1

    def resign(self, mid):
        seat = self.seat_of(mid)
        if seat is None or self.status() != "playing":
            raise GameError("illegal", "Nothing to leave.")
        self.leaving(seat)
        self.seats[seat] = None
        self.left(seat)
        if self.phase != "over" and not any(not bots_mod.is_bot(self.seats[s]) for s in self.taken()):
            self.finish([], "abandoned")
        self.rev += 1

    def leaving(self, seat):                  # the seat is still filled
        pass

    def left(self, seat):                     # the seat is empty now
        if self.phase != "over" and len(self.taken()) < self.MIN:
            self.finish(self.leaders(), "left")

    def leaders(self):
        return []

    def offer_draw(self, mid):
        raise GameError("illegal", "There are no draws in this game.")

    def answer_draw(self, mid, accept):
        raise GameError("illegal", "There are no draws in this game.")

    def rematch(self):
        g = type(self)(self.picker)
        g.seats, g.nick, g.wins, g.opts, g.custom = list(self.seats), dict(self.nick), dict(self.wins), dict(self.opts), list(self.custom)
        self.carry(g)
        if len(g.taken()) >= g.MIN:
            g.start()
        return g

    def carry(self, g):
        pass

    # -- what one member sees
    def needs(self, seat):
        """Is the game waiting for this seat?"""
        return False

    def acting(self):
        return None

    def state(self, seat, full, ask):
        return {}

    def view(self, mid=None, full=False, ask=None):
        seat = self.seat_of(mid)
        playing = self.status() == "playing"
        host = self.host_seat()
        out = {"id": self.id, "kind": self.kind, "title": TITLES[self.kind], "social": True, "party": True, "labels": [f"Seat {i + 1}" for i in range(self.MAX)],
               "seats": list(self.seats), "names": [self.nick.get(m) if m else None for m in self.seats], "status": self.status(),
               "turn": (seat if seat is not None and self.needs(seat) else self.acting()) if playing else None, "host": host, "min": self.MIN, "max": self.MAX,
               "bots": self.BOTS, "late": self.LATE, "active": self.taken() if self.phase else [], "result": self.result(), "drawOffer": None, "moves": self.moves,
               "rev": self.rev, "wins": [self.wins.get(m, 0) if m else 0 for m in self.seats],
               "opts": dict(self.opts), "choices": {k: list(v[1]) for k, v in self.OPTS.items()}, "custom": len(self.custom), "canCustom": self.CUSTOM,
               "phase": self.phase, "ends": round(self.ends * 1000) if self.ends else None, "span": self.span}
        if self.CUSTOM and self.phase is None and seat is not None and seat == host:
            out["customText"] = ", ".join(self.custom)
        out["state"] = self.state(seat, full, ask) if self.phase or self.kind == "agents" else None
        return out

    def public(self, names=None):             # same call as the board games: what somebody without a seat sees
        if names:
            self.nick = dict(names)
        return self.view(None)


class _Scored(Social):
    def setup(self):
        self.score = {}

    def add(self, seat, pts):
        self.score[seat] = self.score.get(seat, 0) + pts

    def leaders(self):
        t = self.taken()
        best = max((self.score.get(s, 0) for s in t), default=0)
        return [s for s in t if self.score.get(s, 0) == best] if best > 0 else []

    def scores(self):
        return {str(s): self.score.get(s, 0) for s in self.taken()}


# --------------------------------------------------------------------------- #
#  One performs, the others type what it is: Draw and Guess, Dumb Charades
# --------------------------------------------------------------------------- #
class _Guessing(_Scored):
    LATE = True
    CUSTOM = True
    PICK, SHOW = 15, 7
    FEED = 60

    def setup(self):
        super().setup()
        self.round, self.order = 0, []
        self.actor = self.word = None
        self.choices, self.got, self.gain, self.feed, self.open = [], [], {}, [], set()
        self.hint_at = []
        self.seq = 0
        self.turn_no = 0

    def joined(self, seat):
        self.score[seat] = 0                  # a seat may be taken over from somebody who left

    def start(self):
        self.next_turn()

    def next_turn(self):
        self.order = [s for s in self.order if self.seats[s] is not None]
        if not self.order:
            if self.round >= self.opts["rounds"]:
                self.finish(self.leaders())
                return
            self.round += 1
            self.order = self.taken()
        self.actor = self.order.pop(0)
        self.turn_no += 1
        self.word, self.got, self.gain, self.open, self.hint_at = None, [], {}, set(), []
        self.fresh()
        self.choices = self.offer()
        self.set_phase("pick", self.PICK)

    def fresh(self):
        pass

    def offer(self):
        raise NotImplementedError

    def own(self, n):
        return self.picker.many(self.custom, n) if self.custom else []

    def do_pick(self, seat, mv):
        if self.phase != "pick" or seat != self.actor or not _is_int(mv.get("i"), 0, len(self.choices) - 1):
            raise GameError("illegal", "You cannot choose a word now.")
        self.perform(self.choices[mv["i"]])

    def perform(self, word):
        self.word = word
        secs = self.opts["secs"]
        self.set_phase("play", secs)
        letters = [i for i, c in enumerate(word) if c.isalnum()]
        n = min(len(letters) // 3, 6) if self.opts.get("hints", True) else 0
        now = time.time()
        self.hint_at = [now + secs * (0.45 + 0.45 * k / max(1, n)) for k in range(n)]

    def due(self):
        if self.phase == "play" and self.hint_at:
            return min(self.ends, self.hint_at[0])
        return super().due()

    def tick(self, now=None):
        now = now or time.time()
        if self.phase == "play" and self.hint_at and self.hint_at[0] <= now < self.ends:
            while self.hint_at and self.hint_at[0] <= now:
                self.hint_at.pop(0)
                hidden = [i for i, c in enumerate(self.word) if c.isalnum() and i not in self.open]
                if len(hidden) > 1:
                    self.open.add(_rng.choice(hidden))
            self.rev += 1
            return True
        return super().tick(now)

    def timeout(self):
        if self.phase == "pick":
            self.perform(_rng.choice(self.choices))
        elif self.phase == "play":
            self.reveal()
        else:
            self.next_turn()

    def reveal(self):
        others = [s for s in self.taken() if s != self.actor]
        if self.got and self.seats[self.actor] is not None:
            pts = round(200 * len(self.got) / max(1, len(others)))
            self.gain[self.actor] = pts
            self.add(self.actor, pts)
        self.set_phase("reveal", self.SHOW)

    def log(self, kind, seat, text="", to=None):
        self.seq += 1
        self.feed.append({"n": self.seq, "k": kind, "seat": seat, "name": self.who(seat), "text": text, "to": to})
        del self.feed[:-self.FEED]

    def credit(self, seat):
        left = max(0.0, (self.ends - time.time()) / max(1, self.span))
        pts = 60 + round(240 * left) + (40 if not self.got else 0)
        self.got.append(seat)
        self.gain[seat] = pts
        self.add(seat, pts)
        self.log("got", seat)
        if all(s in self.got for s in self.taken() if s != self.actor):
            self.reveal()

    def do_guess(self, seat, mv):
        text = _text(mv.get("text"), 80)
        if not text:
            raise GameError("illegal", "Type a guess first.")
        if self.phase != "play":
            self.log("say", seat, text)
            return
        if seat == self.actor or seat in self.got:                   # they know the word: only the others who know may read this
            if seat == self.actor:
                raise GameError("illegal", "You know the word. Let the others guess!")
            self.log("secret", seat, text, to="knowers")
            return
        if W.normal(text) == W.normal(self.word):
            self.credit(seat)
            return
        self.log("say", seat, text)
        if W.close(text, self.word):
            self.log("close", seat, text, to=seat)

    def do_skip(self, seat, mv):
        if seat != self.actor or self.phase not in ("pick", "play"):
            raise GameError("illegal", "Only the player whose turn it is can skip.")
        self.word = self.word or self.choices[0]
        self.reveal()

    def leaving(self, seat):
        if seat == self.actor and self.phase in ("pick", "play"):
            self.word = self.word or self.choices[0]
            self.set_phase("reveal", self.SHOW)
            self.gain = {}
        if seat in self.got:
            self.got.remove(seat)

    def left(self, seat):
        super().left(seat)
        self.score.pop(seat, None)
        if self.phase == "play" and self.got and all(s in self.got for s in self.taken() if s != self.actor):
            self.reveal()

    def needs(self, seat):
        return seat == self.actor and self.phase in ("pick", "play")

    def acting(self):
        return self.actor

    def state(self, seat, full, ask):
        knows = self.phase in ("reveal", "over") or (seat is not None and (seat == self.actor or seat in self.got))
        mask = None
        if self.word:
            mask = [c if (not c.isalnum() or i in self.open) else "" for i, c in enumerate(self.word)]
        feed = [{k: e[k] for k in ("n", "k", "seat", "name", "text")} for e in self.feed
                if e["to"] is None or (e["to"] == "knowers" and knows) or (e["to"] == seat and seat is not None)]
        return {"actor": self.actor, "round": self.round, "rounds": self.opts["rounds"], "turnNo": self.turn_no, "scores": self.scores(), "got": list(self.got),
                "gain": {str(k): v for k, v in self.gain.items()} if self.phase == "reveal" else {}, "mask": mask, "word": self.word if knows else None,
                "choices": list(self.choices) if self.phase == "pick" and seat == self.actor and seat is not None else None, "feed": feed}


class DrawGuess(_Guessing):
    KIND = "draw"
    OPTS = {"rounds": (3, (1, 2, 3, 5, 8)), "secs": (80, (40, 60, 80, 120, 180)), "words": ("mix", ("mix", "easy", "hard", "silly", "own")), "hints": (True, (True, False))}

    def fresh(self):
        self.ink, self.numbers = [], 0

    def setup(self):
        super().setup()
        self.fresh()

    def offer(self):
        p, mode = self.picker, self.opts["words"]
        easy = [w for k, ws in W.CATEGORIES.items() if k != "Ideas and feelings" for w in ws]
        if mode == "own" and self.custom:
            return (self.own(3) + p.many(easy, 3))[:3]
        if mode == "easy":
            out = p.many(easy, 3)
        elif mode == "hard":
            out = p.many(W.HARD, 3)
        elif mode == "silly":
            out = [p.combo() for _ in range(3)]
        else:
            out = [p.one(easy), p.one(W.HARD), p.combo()]
        mine = self.own(1)
        return mine + out[len(mine):]

    def draw(self, mid, ev):
        """One small piece of the drawing. Returns what the others need, or None when it was refused."""
        if self.phase != "play" or self.actor is None or self.seat_of(mid) != self.actor:
            return None
        o = ev.get("o")
        if o == "clear":
            self.ink, self.numbers = [], 0
        elif o == "undo":
            if self.ink:
                self.numbers -= len(self.ink.pop().get("p", ()))
        elif o == "fill":
            p = _points(ev.get("p"), 2)
            if not p or not isinstance(ev.get("c"), str) or not COLOR_RE.match(ev["c"]) or len(self.ink) > 3000:
                return None
            self.ink.append({"f": p, "c": ev["c"]})
            return {"id": self.id, "t": self.turn_no, "o": o, "p": p, "c": ev["c"]}
        elif o in ("new", "add"):
            p = _points(ev.get("p"), 600)
            if not p or self.numbers + len(p) > MAX_NUMBERS:
                return None
            if o == "new":
                if not isinstance(ev.get("c"), str) or not COLOR_RE.match(ev["c"]) or not _is_int(ev.get("s"), 1, 80) or len(self.ink) > 3000:
                    return None
                self.ink.append({"c": ev["c"], "s": ev["s"], "p": p})
                self.numbers += len(p)
                return {"id": self.id, "t": self.turn_no, "o": o, "p": p, "c": ev["c"], "s": ev["s"]}
            if not self.ink or "p" not in self.ink[-1]:
                return None
            self.ink[-1]["p"].extend(p)
            self.numbers += len(p)
            return {"id": self.id, "t": self.turn_no, "o": o, "p": p}
        else:
            return None
        return {"id": self.id, "t": self.turn_no, "o": o}

    def state(self, seat, full, ask):
        out = super().state(seat, full, ask)
        if full:
            out["ink"] = self.ink
        return out


class Charades(_Guessing):
    KIND = "charades"
    PICK = 20
    OPTS = {"rounds": (2, (1, 2, 3, 5)), "secs": (120, (60, 90, 120, 180)), "words": ("mix", ("mix",) + tuple(W.CHARADES) + ("silly", "own")), "hints": (True, (True, False))}
    SIGNS = ("film", "one", "two", "three", "four", "short", "long", "sounds", "opposite", "almost", "wrong")

    def fresh(self):
        self.clues, self.kind_of = [], {}

    def setup(self):
        super().setup()
        self.fresh()

    def offer(self):
        p, mode = self.picker, self.opts["words"]
        self.kind_of = {}
        if mode == "own" and self.custom:
            out = (self.own(3) + p.many(W.ACT, 3))[:3]
            return out
        if mode == "silly":
            return [p.sentence() for _ in range(3)]
        packs = [mode] * 3 if mode in W.CHARADES else _rng.sample(sorted(W.CHARADES), 3)
        out = []
        for k in packs:
            w = p.one([x for x in W.CHARADES[k][1] if x not in out])
            self.kind_of[w] = W.CHARADES[k][0]
            out.append(w)
        mine = self.own(1)
        return mine + out[len(mine):]

    def _acting(self, seat):
        if self.phase != "play" or seat != self.actor:
            raise GameError("illegal", "Only the player who is acting can do that.")

    def do_emoji(self, seat, mv):
        self._acting(seat)
        e = _text(mv.get("e"), 16)
        if not e or any(c.isalnum() or c.isascii() for c in e):
            raise GameError("illegal", "Emojis only, no words.")
        self.clues.append({"e": e})
        del self.clues[:-30]

    def do_sign(self, seat, mv):
        self._acting(seat)
        if mv.get("s") not in self.SIGNS:
            raise GameError("illegal", "Unknown sign.")
        self.clues.append({"s": mv["s"]})
        del self.clues[:-30]

    def do_wipe(self, seat, mv):
        self._acting(seat)
        self.clues = []

    def do_award(self, seat, mv):
        """Somebody shouted the answer in the call."""
        self._acting(seat)
        s = mv.get("seat")
        if not _is_int(s, 0, self.MAX - 1) or self.seats[s] is None or s == self.actor or s in self.got:
            raise GameError("illegal", "Pick a player who is still guessing.")
        self.credit(s)

    def state(self, seat, full, ask):
        out = super().state(seat, full, ask)
        out["clues"] = list(self.clues)
        out["category"] = self.kind_of.get(self.word)
        if out["choices"]:
            out["kinds"] = [self.kind_of.get(w, "") for w in out["choices"]]
        return out


# --------------------------------------------------------------------------- #
#  Sketch Phone: write, draw, describe, draw ... then look at what came of it
# --------------------------------------------------------------------------- #
class SketchPhone(Social):
    KIND, MIN, MAX = "phone", 3, 12
    CUSTOM = False
    OPTS = {"secs": (90, (45, 60, 90, 120, 180)), "pages": (8, (4, 6, 8, 12))}
    WRITE, GRACE = 60, 3

    def setup(self):
        self.order, self.books, self.step, self.steps = [], [], 0, 0
        self.done = set()
        self.ideas = {}
        self.names = {}
        self.book = self.page = 0

    def start(self):
        self.order = self.taken()
        _rng.shuffle(self.order)
        self.names = {s: self.who(s) for s in self.order}
        self.steps = min(len(self.order), self.opts["pages"])
        self.books = [[] for _ in self.order]
        self.step = 0
        self.open_step()

    def open_step(self):
        self.done = set()
        self.ideas = {s: self.picker.sentence() for s in self.order} if self.step == 0 else {}
        self.set_phase("make", (self.WRITE if self.step % 2 == 0 else self.opts["secs"]) + self.GRACE)
        for s in self.order:                                           # people who left: the computer keeps their books going
            if self.seats[s] is None:
                self.fill(s)
        self.advance()

    def index(self, seat):
        """Which book this player holds in this step."""
        return (self.order.index(seat) - self.step) % len(self.order)

    def put(self, seat, page):
        b = self.books[self.index(seat)]
        del b[self.step:]
        b.append({"seat": seat, "name": self.names.get(seat) or self.who(seat), **page})
        self.done.add(seat)

    def fill(self, seat):
        self.put(seat, {"text": self.ideas.get(seat) or self.picker.sentence(), "auto": True} if self.step % 2 == 0 else {"ink": [], "auto": True})

    def advance(self):
        if self.phase != "make" or not all(s in self.done for s in self.order):
            return
        self.step += 1
        if self.step < self.steps:
            self.open_step()
        else:
            self.book = self.page = 0
            self.set_phase("show")

    def timeout(self):
        for s in self.order:
            if s not in self.done:
                self.fill(s)
        self.advance()

    def _making(self, seat, drawing):
        if self.phase != "make" or seat not in self.order:
            raise GameError("illegal", "Not now.")
        if (self.step % 2 == 1) != drawing:
            raise GameError("late", "That page is finished.")

    def do_write(self, seat, mv):
        self._making(seat, False)
        text = _text(mv.get("text"), 120)
        if not text and mv.get("step") == self.step and self.step == 0:
            text = self.ideas.get(seat, "")
        if not text:
            raise GameError("illegal", "Write something first.")
        if mv.get("step") != self.step:
            raise GameError("late", "That page is finished.")
        self.put(seat, {"text": text})
        self.advance()

    def do_sketch(self, seat, mv):
        self._making(seat, True)
        if mv.get("step") != self.step:
            raise GameError("late", "That page is finished.")
        self.put(seat, {"ink": clean_drawing(mv.get("ink"))})
        self.advance()

    def do_edit(self, seat, mv):
        if self.phase != "make" or seat not in self.done:
            raise GameError("illegal", "Not now.")
        self.done.discard(seat)

    def do_idea(self, seat, mv):
        if self.phase != "make" or self.step != 0 or seat not in self.order:
            raise GameError("illegal", "Not now.")
        self.ideas[seat] = self.picker.sentence()

    def do_turn_page(self, seat, mv):
        if self.phase != "show" or seat != self.host_seat():
            raise GameError("not_host", "The first player turns the pages.")
        if mv.get("back"):
            if self.page > 0:
                self.page -= 1
            elif self.book > 0:
                self.book -= 1
                self.page = self.steps - 1
        elif self.page < self.steps - 1:
            self.page += 1
        elif self.book < len(self.books) - 1:
            self.book, self.page = self.book + 1, 0
        else:
            self.finish([], "finished")

    def left(self, seat):
        if self.phase == "make" and len(self.taken()) >= 2:
            if seat not in self.done:
                self.fill(seat)
            self.advance()
        elif self.phase == "make":
            super().left(seat)

    def needs(self, seat):
        return (self.phase == "make" and seat in self.order and seat not in self.done) or (self.phase == "show" and seat == self.host_seat())

    @staticmethod
    def _page(p, full):
        out = {k: p[k] for k in ("seat", "name", "text", "auto") if k in p}
        if "ink" in p:
            out["drawing"] = True
            if full:
                out["ink"] = p["ink"]
        return out

    def state(self, seat, full, ask):
        out = {"step": self.step, "steps": self.steps, "done": sorted(self.done), "of": len(self.order), "bookCount": len(self.books)}
        if self.phase == "make":
            if seat is not None and seat in self.order:
                b = self.index(seat)
                task = {"type": "write" if self.step == 0 else "draw" if self.step % 2 else "describe", "done": seat in self.done, "idea": self.ideas.get(seat)}
                if self.step:
                    task["from"] = self._page(self.books[b][self.step - 1], full)
                    task["from"].pop("name", None)                      # who made it stays a surprise
                    task["from"].pop("seat", None)
                    task["key"] = f"{b}.{self.step - 1}"
                if len(self.books[b]) > self.step:
                    task["mine"] = self._page(self.books[b][self.step], full)
                out["task"] = task
        elif self.phase in ("show", "over"):
            i, upto = self.book, self.page
            if self.phase == "over" and self.steps and all(len(b) == self.steps for b in self.books):
                i, upto = (ask if _is_int(ask, 0, len(self.books) - 1) else 0), self.steps - 1
            if self.books and len(self.books[i]) > upto:
                out.update(book=i, page=upto, owner=self.books[i][0]["name"], pages=[self._page(p, full) for p in self.books[i][: upto + 1]], owners=[b[0]["name"] for b in self.books])
        return out


# --------------------------------------------------------------------------- #
#  Last Card
# --------------------------------------------------------------------------- #
COLORS = "rgby"


def _deck():
    cards = []
    for c in COLORS:
        for v in ["0"] + [str(n) for n in range(1, 10)] * 2 + ["skip", "rev", "+2"] * 2:
            cards.append((c, v))
    cards += [("w", "wild")] * 4 + [("w", "+4")] * 4
    return [{"id": i, "c": c, "v": v} for i, (c, v) in enumerate(cards)]


class LastCard(Social):
    KIND, MIN, MAX = "lastcard", 2, 8
    BOTS = True
    OPTS = {"secs": (45, (20, 45, 90)), "stack": (False, (False, True)), "hand": (7, (5, 7, 10))}

    def setup(self):
        self.hands, self.pile, self.stock = {}, [], []
        self.turn = None
        self.dir = 1
        self.color = None
        self.drawn = None                     # the card just drawn, which may still be played
        self.owed = 0                         # cards to draw when +2 / +4 are piled up
        self.called = set()
        self.risk = None                      # has one card and did not say so
        self.last = None
        self.seq = 0

    def start(self):
        t = self.taken()
        self.stock = _deck()
        _rng.shuffle(self.stock)
        self.hands = {s: [self.stock.pop() for _ in range(self.opts["hand"])] for s in t}
        i = next(i for i in range(len(self.stock) - 1, -1, -1) if self.stock[i]["v"].isdigit())
        self.pile = [self.stock.pop(i)]
        self.color = self.pile[-1]["c"]
        self.go(_rng.choice(t))

    def go(self, seat):
        self.turn, self.drawn = seat, None
        self.set_phase("play", self.opts["secs"])

    def after(self, seat, n=1):
        """The seat n places further on."""
        order = sorted(self.hands)
        if seat not in order:                                          # this player has just left
            order = sorted(order + [seat])
            i = order.index(seat)
            nxt = order[(i + self.dir) % len(order)]
            return nxt
        return order[(order.index(seat) + self.dir * n) % len(order)]

    def take(self, seat, n):
        got = []
        for _ in range(n):
            if not self.stock:
                top = self.pile.pop()
                self.stock, self.pile = self.pile, [top]
                _rng.shuffle(self.stock)
            if not self.stock:
                break
            got.append(self.stock.pop())
        self.hands[seat].extend(got)
        if len(self.hands[seat]) > 1:
            self.called.discard(seat)
            if self.risk == seat:
                self.risk = None
        return got

    def fits(self, seat, card):
        top = self.pile[-1]
        if self.owed:
            return card["v"] == top["v"] or (card["v"] == "+4")
        if card["v"] == "wild":
            return True
        if card["v"] == "+4":                                          # only when you have nothing of the colour asked for
            return not any(c["c"] == self.color for c in self.hands[seat])
        return card["c"] == self.color or (card["v"] == top["v"])

    def legal(self, seat):
        if self.phase != "play" or seat != self.turn:
            return []
        cards = [c for c in self.hands[seat] if self.drawn is None or c["id"] == self.drawn]
        return [c["id"] for c in cards if self.fits(seat, c)]

    def note(self, seat, what, **more):
        self.seq += 1
        self.last = {"n": self.seq, "seat": seat, "name": self.who(seat), "what": what, **more}

    def do_play(self, seat, mv):
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        if mv.get("card") not in self.legal(seat):
            raise GameError("illegal", "That card does not fit.")
        card = next(c for c in self.hands[seat] if c["id"] == mv["card"])
        color = card["c"]
        if color == "w":
            color = mv.get("color")
            if color not in tuple(COLORS):
                raise GameError("illegal", "Choose a colour.")
        self.hands[seat].remove(card)
        self.pile.append(card)
        self.color = color
        self.risk = None                                               # too late to catch the one before
        self.note(seat, "play", card=card, color=color)
        if not self.hands[seat]:
            self.finish([seat], "empty")
            return
        if len(self.hands[seat]) == 1 and seat not in self.called:
            self.risk = seat
        two = len(self.hands) == 2
        v = card["v"]
        if v == "rev":
            self.dir = -self.dir
            self.go(seat if two else self.after(seat))
        elif v == "skip":
            self.last["skipped"] = self.after(seat)
            self.go(self.after(seat, 2))
        elif v in ("+2", "+4"):
            n = int(v[1])
            victim = self.after(seat)
            if self.opts["stack"]:
                self.owed += n
                self.go(victim)
            else:
                self.take(victim, n)
                self.last.update(victim=victim, count=n)
                self.go(self.after(seat, 2))
        else:
            self.go(self.after(seat))

    def do_draw(self, seat, mv):
        if seat != self.turn or self.drawn is not None:
            raise GameError("illegal", "You cannot draw now.")
        self.risk = None if self.risk != seat else self.risk
        if self.owed:
            n, self.owed = self.owed, 0
            self.take(seat, n)
            self.note(seat, "owed", count=n)
            self.go(self.after(seat))
            return
        got = self.take(seat, 1)
        self.note(seat, "draw", count=len(got))
        if got and self.fits(seat, got[0]):
            self.drawn = got[0]["id"]
        else:
            self.go(self.after(seat))

    def do_pass(self, seat, mv):
        if seat != self.turn or self.drawn is None:
            raise GameError("illegal", "Draw a card first.")
        self.note(seat, "pass")
        self.go(self.after(seat))

    def do_call(self, seat, mv):
        n = len(self.hands.get(seat, ()))
        if n > 2 or (n == 2 and seat != self.turn) or n == 0:
            raise GameError("illegal", "Say it when you are about to have one card left.")
        self.called.add(seat)
        if self.risk == seat:
            self.risk = None
        self.note(seat, "call")

    def do_catch(self, seat, mv):
        if self.risk is None or self.risk == seat:
            raise GameError("illegal", "There is nobody to catch.")
        victim, self.risk = self.risk, None
        self.take(victim, 2)
        self.note(seat, "catch", victim=victim, count=2)

    def timeout(self):
        s = self.turn
        if self.drawn is not None:
            self.do_pass(s, {})
        else:
            self.do_draw(s, {})
            if self.phase == "play" and self.turn == s and self.drawn is not None:
                self.do_pass(s, {})

    def leaving(self, seat):
        cards = self.hands.pop(seat, [])
        self.stock[0:0] = cards
        self.called.discard(seat)
        if self.risk == seat:
            self.risk = None

    def left(self, seat):
        if self.phase == "over":
            return
        if len(self.hands) < 2:
            self.finish(list(self.hands), "left")
        elif self.turn == seat:
            self.go(self.after(seat))

    def needs(self, seat):
        return self.phase == "play" and seat == self.turn

    def acting(self):
        return self.turn

    def state(self, seat, full, ask):
        return {"counts": {str(s): len(h) for s, h in self.hands.items()}, "hand": list(self.hands.get(seat, ())) if seat is not None else [], "legal": self.legal(seat) if seat is not None else [],
                "top": self.pile[-1] if self.pile else None, "color": self.color, "dir": self.dir, "drawn": self.drawn if seat == self.turn else None, "hasDrawn": self.drawn is not None, "owed": self.owed,
                "called": sorted(self.called), "risk": self.risk, "last": self.last, "stock": len(self.stock),
                "shown": {str(s): h for s, h in self.hands.items()} if self.phase == "over" else None}

    def bot_pause(self):
        """Leave people a moment to say "last card" or to catch somebody who did not."""
        return 1.6 if self.risk is not None else 0.4

    def bot_moves(self, seat, level, rng):
        """Options for a computer player, best first."""
        out = []
        if self.risk is not None and self.risk != seat and rng.random() < {"easy": 0.1, "medium": 0.35, "hard": 0.7}[level]:
            out.append({"a": "catch"})
        if self.risk == seat and rng.random() < 0.5:
            out.append({"a": "call"})
        if seat != self.turn:
            return out
        hand = self.hands[seat]
        if len(hand) == 2 and seat not in self.called and self.legal(seat) and rng.random() < {"easy": 0.5, "medium": 0.85, "hard": 1.0}[level]:
            out.append({"a": "call"})
        ok = [c for c in hand if c["id"] in self.legal(seat)]
        colors = {c: sum(1 for x in hand if x["c"] == c) for c in COLORS}
        best = max(COLORS, key=lambda c: (colors[c], rng.random()))
        if level == "easy":
            rng.shuffle(ok)
        else:
            danger = min(len(h) for s, h in self.hands.items() if s != seat) <= 2
            weight = {"+4": 6 if danger else -6, "wild": -4, "+2": 5 if danger else 2, "skip": 4 if danger else 2, "rev": 2}
            ok.sort(key=lambda c: weight.get(c["v"], 1) + (colors.get(c["c"], 0) * 0.5 if level == "hard" else 0), reverse=True)
        out += [{"a": "play", "card": c["id"], "color": best} for c in ok]
        out.append({"a": "draw"} if self.drawn is None else {"a": "pass"})
        return out


# --------------------------------------------------------------------------- #
#  Word Agents: two teams, twenty-five words
# --------------------------------------------------------------------------- #
class WordAgents(Social):
    KIND, MIN, MAX = "agents", 4, 12
    CUSTOM = True
    LATE = True
    OPTS = {"secs": (0, (0, 90, 150, 240)), "words": ("mix", ("mix", "own"))}
    TEAMS = ("Red", "Blue")

    def setup(self):
        self.team, self.lead = {}, {}         # seat -> 0/1; team -> seat of the clue giver
        self.cards = []
        self.now = 0
        self.clue = None
        self.tries = 0
        self.marks = {}
        self.log = []

    def side(self, t):
        return [s for s in self.taken() if self.team.get(s) == t]

    def joined(self, seat):
        a, b = len(self.side(0)), len(self.side(1))
        self.team[seat] = 0 if a <= b else 1
        if self.phase is None:
            self.fix()

    def stand(self, mid):
        s = self.seat_of(mid)
        super().stand(mid)
        if s is not None:
            self.team.pop(s, None)
            self.fix()

    def fix(self):
        """Every team that has people has one clue giver."""
        for t in (0, 1):
            side = self.side(t)
            if self.lead.get(t) not in side:
                self.lead[t] = side[0] if side else None

    def do_team(self, seat, mv):
        if self.phase is not None:
            raise GameError("started", "Teams are fixed once the game runs.")
        t = mv.get("t")
        if t not in (0, 1) or isinstance(t, bool):
            raise GameError("illegal", "Unknown team.")
        for k in (0, 1):
            if self.lead.get(k) == seat:
                self.lead[k] = None
        self.team[seat] = t
        if mv.get("lead"):
            self.lead[t] = seat
        self.fix()
        if not mv.get("lead") and self.lead.get(t) == seat:                 # stepping down: somebody else on the team gives the clues
            other = [s for s in self.side(t) if s != seat]
            if other:
                self.lead[t] = other[0]

    def do_mix(self, seat, mv):
        if self.phase is not None or seat != self.host_seat():
            raise GameError("not_host", "Only the first player can mix the teams.")
        t = self.taken()
        _rng.shuffle(t)
        self.team = {s: i % 2 for i, s in enumerate(t)}
        self.lead = {}
        self.fix()

    def begin(self, mid):
        if self.phase is None and any(len(self.side(t)) < 2 for t in (0, 1)) and len(self.taken()) >= self.MIN:
            raise GameError("teams", "Each team needs at least two players.")
        super().begin(mid)

    def start(self):
        self.fix()
        pool = list(W.AGENTS)
        own = self.custom if self.opts["words"] == "own" else []
        ws = self.picker.many(own, min(25, len(own))) if own else []
        have = {W.normal(w) for w in ws}
        ws += self.picker.many([w for w in pool if W.normal(w) not in have], 25 - len(ws))
        _rng.shuffle(ws)
        self.now = _rng.randrange(2)
        kinds = [self.now] * 9 + [1 - self.now] * 8 + [2] * 7 + [3]
        _rng.shuffle(kinds)
        self.cards = [{"w": w, "k": k, "open": False} for w, k in zip(ws, kinds)]
        self.await_clue()

    def carry(self, g):
        g.team, g.lead = dict(self.team), {}
        for t in (0, 1):                                               # somebody else gives the clues next time
            side = [s for s in sorted(self.team) if self.team[s] == t and self.seats[s] is not None]
            old = self.lead.get(t)
            g.lead[t] = side[(side.index(old) + 1) % len(side)] if old in side else (side[0] if side else None)

    def rematch(self):
        g = super().rematch()
        if g.phase is not None and any(len(g.side(t)) < 2 for t in (0, 1)):
            h = type(self)(self.picker)
            h.seats, h.nick, h.wins, h.opts, h.custom = list(self.seats), dict(self.nick), dict(self.wins), dict(self.opts), list(self.custom)
            h.team, h.lead = g.team, g.lead
            h.fix()
            return h
        return g

    def await_clue(self):
        self.clue, self.tries, self.marks = None, 0, {}
        self.set_phase("clue", self.opts["secs"] or None)

    def swap(self):
        self.now = 1 - self.now
        self.await_clue()

    def remaining(self, t):
        return sum(1 for c in self.cards if c["k"] == t and not c["open"])

    def do_clue(self, seat, mv):
        if self.phase != "clue" or seat != self.lead.get(self.now):
            raise GameError("illegal", "It is not your turn to give a clue.")
        word = _text(mv.get("word"), 30)
        n = mv.get("n")
        key = W.normal(word)
        if not key or " " in word:
            raise GameError("illegal", "A clue is one single word.")
        if not _is_int(n, 0, 9):
            raise GameError("illegal", "Choose a number from 0 to 9.")
        for c in self.cards:
            w = W.normal(c["w"])
            if not c["open"] and (w == key or (len(w) > 3 and w in key) or (len(key) > 3 and key in w)):
                raise GameError("illegal", f"Too close to “{c['w']}”, which is on the table.")
        self.clue = {"word": word, "n": n}
        self.tries = 0
        self.log.append({"t": self.now, "word": word, "n": n, "hits": []})
        self.set_phase("guess", self.opts["secs"] or None)

    def _guesser(self, seat):
        if self.phase != "guess" or self.team.get(seat) != self.now or seat == self.lead.get(self.now):
            raise GameError("illegal", "Your team is not guessing now.")

    def do_mark(self, seat, mv):
        self._guesser(seat)
        i = mv.get("i")
        if not _is_int(i, 0, 24) or self.cards[i]["open"]:
            raise GameError("illegal", "Pick a word that is still closed.")
        if self.marks.get(seat) == i:
            del self.marks[seat]
        else:
            self.marks[seat] = i

    def do_open(self, seat, mv):
        self._guesser(seat)
        i = mv.get("i")
        if not _is_int(i, 0, 24) or self.cards[i]["open"]:
            raise GameError("illegal", "Pick a word that is still closed.")
        c = self.cards[i]
        c["open"] = True
        self.tries += 1
        self.marks = {}
        self.log[-1]["hits"].append({"w": c["w"], "k": c["k"]})
        if c["k"] == 3:
            self.finish(self.side(1 - self.now), "assassin")
            return
        for t in (0, 1):
            if not self.remaining(t):
                self.finish(self.side(t), "all")
                return
        limit = 99 if self.clue["n"] == 0 else self.clue["n"] + 1
        if c["k"] != self.now or self.tries >= limit:
            self.swap()

    def do_stop(self, seat, mv):
        self._guesser(seat)
        if not self.tries:
            raise GameError("illegal", "Guess at least one word first.")
        self.swap()

    def timeout(self):
        self.swap()

    def left(self, seat):
        t = self.team.pop(seat, None)
        self.marks.pop(seat, None)
        self.fix()
        for k in (0, 1):
            if len(self.side(k)) < 2 and self.phase != "over":
                self.finish(self.side(1 - k), "left")
        if self.phase == "guess" and t == self.now and not [s for s in self.side(t) if s != self.lead.get(t)]:
            self.swap()

    def needs(self, seat):
        if self.team.get(seat) != self.now:
            return False
        lead = seat == self.lead.get(self.now)
        return lead if self.phase == "clue" else self.phase == "guess" and not lead

    def acting(self):
        return self.lead.get(self.now) if self.phase == "clue" else None

    def state(self, seat, full, ask):
        sees = self.phase == "over" or (seat is not None and self.phase and seat in self.lead.values())
        return {"team": {str(s): t for s, t in self.team.items()}, "lead": [self.lead.get(0), self.lead.get(1)], "now": self.now, "clue": self.clue, "tries": self.tries,
                "cards": [{"w": c["w"], "open": c["open"], "k": c["k"] if c["open"] or sees else None} for c in self.cards],
                "left": [self.remaining(0), self.remaining(1)] if self.cards else [0, 0], "marks": {str(s): i for s, i in self.marks.items()}, "log": self.log[-12:],
                "won": self.team.get(self.outcome["winners"][0]) if self.outcome and self.outcome["winners"] else None}


# --------------------------------------------------------------------------- #
#  Imposter: everybody knows the word but one
# --------------------------------------------------------------------------- #
class Imposter(_Scored):
    KIND, MIN, MAX = "imposter", 3, 12
    CUSTOM = True
    OPTS = {"rounds": (3, (1, 3, 5, 8)), "laps": (2, (1, 2, 3)), "secs": (45, (30, 45, 60, 90)), "words": ("mix", ("mix", "own"))}
    VOTE, STEAL, SHOW = 60, 30, 14

    def setup(self):
        super().setup()
        self.round = 0
        self.fake = self.word = self.category = None
        self.queue, self.clues, self.votes, self.end = [], [], {}, None
        self.gain = {}

    def start(self):
        self.next_round()

    def next_round(self):
        if self.round >= self.opts["rounds"]:
            self.finish(self.leaders())
            return
        self.round += 1
        cat = _rng.choice([k for k in W.CATEGORIES if k not in ("Ideas and feelings", "Body")])
        pool = W.CATEGORIES[cat]
        if self.custom and self.opts["words"] == "own":
            cat, pool = "Your own words", self.custom
        self.category, self.word = cat, self.picker.one(pool)
        t = self.taken()
        self.fake = _rng.choice(t)
        _rng.shuffle(t)
        self.queue = t * self.opts["laps"]
        self.clues, self.votes, self.end, self.gain = [], {}, None, {}
        self.set_phase("clue", self.opts["secs"])

    def next_clue(self):
        if self.queue:
            self.queue.pop(0)
        self.queue = [s for s in self.queue if self.seats[s] is not None]
        if self.queue:
            self.set_phase("clue", self.opts["secs"])
        else:
            self.set_phase("vote", self.VOTE)

    def do_clue(self, seat, mv):
        if self.phase != "clue" or not self.queue or self.queue[0] != seat:
            raise GameError("not_your_turn", "It is not your turn.")
        text = _text(mv.get("text"), 40)
        if not W.normal(text):
            raise GameError("illegal", "Say something about the word.")
        if seat != self.fake and W.normal(self.word) in W.normal(text):
            raise GameError("illegal", "That gives the word away.")
        self.clues.append({"seat": seat, "name": self.who(seat), "text": text})
        self.next_clue()

    def do_vote(self, seat, mv):
        s = mv.get("seat")
        if self.phase != "vote" or not _is_int(s, 0, self.MAX - 1) or self.seats[s] is None or s == seat:
            raise GameError("illegal", "Vote for another player.")
        self.votes[seat] = s
        if len(self.votes) >= len(self.taken()):
            self.count()

    def count(self):
        n = {}
        for s in self.votes.values():
            n[s] = n.get(s, 0) + 1
        top = max(n.values(), default=0)
        accused = [s for s, k in n.items() if k == top]
        if accused == [self.fake]:
            self.set_phase("steal", self.STEAL)
        else:
            self.close("escaped")

    def do_steal(self, seat, mv):
        if self.phase != "steal" or seat != self.fake:
            raise GameError("illegal", "Only the imposter can do that.")
        text = _text(mv.get("text"), 40)
        if not text:
            raise GameError("illegal", "Type your guess.")
        self.close("stolen" if W.normal(text) == W.normal(self.word) or W.close(text, self.word) else "caught", text)

    def close(self, how, said=None):
        self.end = {"how": how, "said": said}
        self.gain = {}
        if how in ("escaped", "stolen"):
            self.gain[self.fake] = 3 if how == "escaped" else 2
        if how in ("caught", "stolen"):
            for s, v in self.votes.items():
                if v == self.fake and s != self.fake:
                    self.gain[s] = 2 if how == "caught" else 1
        for s, p in self.gain.items():
            if self.seats[s] is not None:
                self.add(s, p)
        self.set_phase("reveal", self.SHOW)

    def do_next(self, seat, mv):
        if self.phase != "reveal" or seat != self.host_seat():
            raise GameError("not_host", "The first player goes on.")
        self.next_round()

    def timeout(self):
        if self.phase == "clue":
            s = self.queue[0]
            self.clues.append({"seat": s, "name": self.who(s), "text": ""})
            self.next_clue()
        elif self.phase == "vote":
            self.count()
        elif self.phase == "steal":
            self.close("caught")
        else:
            self.next_round()

    def left(self, seat):
        super().left(seat)
        if self.phase == "over":
            return
        self.votes = {a: b for a, b in self.votes.items() if a != seat and b != seat}
        if seat == self.fake and self.phase in ("clue", "vote", "steal"):
            self.close("left")
        elif self.phase == "clue" and self.queue and self.queue[0] == seat:
            self.next_clue()
        elif self.phase == "vote" and len(self.votes) >= len(self.taken()):
            self.count()

    def needs(self, seat):
        return {"clue": bool(self.queue) and self.queue[0] == seat, "vote": seat not in self.votes, "steal": seat == self.fake}.get(self.phase, False)

    def acting(self):
        return self.queue[0] if self.phase == "clue" and self.queue else None

    def state(self, seat, full, ask):
        shown = self.phase in ("reveal", "over")
        return {"round": self.round, "rounds": self.opts["rounds"], "scores": self.scores(), "category": self.category, "queue": list(self.queue), "clues": list(self.clues),
                "voted": sorted(self.votes), "votes": {str(a): b for a, b in self.votes.items()} if self.phase in ("steal", "reveal", "over") else ({str(seat): self.votes[seat]} if seat in self.votes else {}),
                "you": None if seat is None else "imposter" if seat == self.fake else "crew",
                "word": self.word if shown or (seat is not None and seat != self.fake) else None, "fake": self.fake if shown or self.phase == "steal" else None,
                "end": self.end, "gain": {str(k): v for k, v in self.gain.items()} if self.phase == "reveal" else {}}


ENGINES = {c.KIND: c for c in (DrawGuess, SketchPhone, LastCard, WordAgents, Charades, Imposter)}


def new(kind, picker=None):
    if kind not in ENGINES:
        raise GameError("bad_game", "Unknown game.")
    return ENGINES[kind](picker)
