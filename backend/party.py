"""Board games for three or more people: Ludo, Snakes and Ladders and Business (a Monopoly-style game with Indian cities).

Like games.py the server is the referee and the dice live here, so nobody can cheat or roll twice. A table has MAX seats
(a seat number is also the player's colour). People sit down, the person in the first taken seat starts the game once at
least MIN seats are filled, and anyone who walks out of a running game leaves it (their pieces go back to the bank).

    PartySession    seats, "begin", resign-as-leave, result, rematch  (same outward shape as games.GameSession)
    Ludo            4 tokens each, a 6 to leave the base, captures, safe squares, exact roll into home
    SnakesLadders   the classic 100-square board
    Business        buy, rent, sets, houses and hotels, mortgages, jail, luck cards, bankruptcy (no trading or auctions)

Engines work with seat numbers directly: Engine(seats=[0, 2], rng=...) -> turn_seat(), move(seat, mv), eliminate(seat),
outcome() -> ("finished", winner) | None, public(), restore(pub).
"""
import random
import bots as bots_mod
import re
import secrets

from games import GameError, TITLES

SYS_RNG = random.SystemRandom()


def _seat_list(value, lo, hi):
    return isinstance(value, list) and all(isinstance(x, int) and not isinstance(x, bool) and lo <= x < hi for x in value) and len(set(value)) == len(value)


class _Base:
    MIN, MAX = 2, 4
    LABELS = ()

    def _next(self, seat):
        i = self.seats.index(seat)
        return self.seats[(i + 1) % len(self.seats)]

    def outcome(self):
        return ("finished", self.winner) if self.winner is not None else None

    def _drop(self, seat):
        """Remove `seat` from the table; hands the turn on and declares the last player standing the winner."""
        if seat not in self.seats:
            return
        was_turn = self.turn == seat
        nxt = self._next(seat)
        self.seats.remove(seat)
        if len(self.seats) == 1 and self.winner is None:
            self.winner = self.seats[0]
        if was_turn and self.seats:
            self.turn = nxt if nxt in self.seats else self.seats[0]
            self._fresh_turn()

    def _fresh_turn(self):
        pass


# --------------------------------------------------------------------------- #
#  Ludo
# --------------------------------------------------------------------------- #
class Ludo(_Base):
    kind = "ludo"
    MIN, MAX = 2, 4
    LABELS = ("Red", "Green", "Yellow", "Blue")
    HOME = 56                                   # progress: -1 base, 0..50 around the board, 51..55 home column, 56 home
    SAFE = frozenset([0, 13, 26, 39, 8, 21, 34, 47])      # start squares and the star squares, as board positions

    def __init__(self, seats, rng=None):
        self.rng = rng or SYS_RNG
        self.seats = list(seats)
        self.tok = {s: [-1] * 4 for s in self.seats}
        self.turn = self.seats[0]
        self.dice = None                        # a rolled value waiting for a token to be chosen
        self.last = None
        self.sixes = 0
        self.winner = None
        self.log = "Roll the dice. A six brings a token out."

    @staticmethod
    def square(seat, p):
        return (13 * seat + p) % 52

    def legal_tokens(self, seat, d):
        out = []
        for i, p in enumerate(self.tok[seat]):
            if p == -1:
                if d == 6:
                    out.append(i)
            elif p + d <= self.HOME:
                out.append(i)
        return out

    def turn_seat(self):
        return self.turn

    def _pass(self):
        self.dice = None
        self.sixes = 0
        self.turn = self._next(self.turn)

    def move(self, seat, mv):
        if self.winner is not None:
            raise GameError("over", "The game is over.")
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        act = mv.get("a") if isinstance(mv, dict) else None
        if act == "roll":
            if self.dice is not None:
                raise GameError("illegal", "Move one of your tokens first.")
            d = self.rng.randint(1, 6)
            self.last = {"seat": seat, "value": d}
            self.sixes = self.sixes + 1 if d == 6 else 0
            if self.sixes == 3:
                self.log = f"{self.LABELS[seat]} rolled three sixes in a row and loses the turn."
                self._pass()
                return
            if not self.legal_tokens(seat, d):
                self.log = f"{self.LABELS[seat]} rolled {d}: no token can move."
                self._pass()
                return
            self.dice = d
            self.log = f"{self.LABELS[seat]} rolled {d}."
        elif act == "move":
            if self.dice is None:
                raise GameError("illegal", "Roll the dice first.")
            i = mv.get("token")
            if isinstance(i, bool) or not isinstance(i, int) or i not in self.legal_tokens(seat, self.dice):
                raise GameError("illegal", "That token cannot move.")
            self._move_token(seat, i)
        else:
            raise GameError("illegal", "Roll the dice or move a token.")

    def _move_token(self, seat, i):
        d = self.dice
        p = self.tok[seat][i]
        np_ = 0 if p == -1 else p + d
        self.tok[seat][i] = np_
        captured = 0
        if 0 <= np_ <= 50:
            sq = self.square(seat, np_)
            if sq not in self.SAFE:
                for o in self.seats:
                    if o == seat:
                        continue
                    for j, q in enumerate(self.tok[o]):
                        if 0 <= q <= 50 and self.square(o, q) == sq:
                            self.tok[o][j] = -1
                            captured += 1
        home = np_ == self.HOME
        msg = f"{self.LABELS[seat]} moved {d}"
        if captured:
            msg += f" and sent {captured} token{'s' if captured > 1 else ''} back to base"
        if home:
            msg += " and got a token home"
        self.log = msg + "."
        self.dice = None
        if all(q == self.HOME for q in self.tok[seat]):
            self.winner = seat
            self.log = f"{self.LABELS[seat]} wins!"
            return
        if d == 6 or captured or home:
            return                                  # roll again
        self._pass()

    def _fresh_turn(self):
        self.dice = None
        self.sixes = 0

    def eliminate(self, seat):
        if seat in self.tok:
            self.log = f"{self.LABELS[seat]} left the game."
        self._drop(seat)

    def public(self):
        legal = self.legal_tokens(self.turn, self.dice) if self.dice is not None and self.winner is None else []
        return {"tokens": {str(s): list(self.tok[s]) for s in self.seats}, "seats": list(self.seats), "turn": self.turn, "dice": self.dice, "last": self.last,
                "legal": legal, "log": self.log, "winner": self.winner, "sixes": self.sixes}

    @classmethod
    def restore(cls, pub):
        try:
            seats = pub["seats"]
            if not _seat_list(seats, 0, 4) or len(seats) < 1:
                raise ValueError
            g = cls(seats)
            for s in seats:
                t = pub["tokens"][str(s)]
                if not (isinstance(t, list) and len(t) == 4 and all(isinstance(x, int) and -1 <= x <= 56 for x in t)):
                    raise ValueError
                g.tok[s] = list(t)
            g.turn = pub["turn"] if pub["turn"] in seats else seats[0]
            d = pub.get("dice")
            g.dice = d if d in (1, 2, 3, 4, 5, 6) and g.legal_tokens(g.turn, d) else None
            g.sixes = pub.get("sixes") if pub.get("sixes") in (0, 1, 2) else 0
            w = pub.get("winner")
            g.winner = w if w in seats else None
            g.log = str(pub.get("log") or "")[:120]
            return g
        except (KeyError, TypeError, ValueError):
            raise GameError("bad_state", "Invalid game.")


# --------------------------------------------------------------------------- #
#  Snakes and Ladders
# --------------------------------------------------------------------------- #
LADDERS = {1: 38, 4: 14, 9: 31, 21: 42, 28: 84, 36: 44, 51: 67, 71: 91, 80: 100}
SNAKES = {16: 6, 47: 26, 49: 11, 56: 53, 62: 19, 64: 60, 87: 24, 93: 73, 95: 75, 98: 78}


class SnakesLadders(_Base):
    kind = "snakes"
    MIN, MAX = 2, 4
    LABELS = ("Red", "Green", "Yellow", "Blue")

    def __init__(self, seats, rng=None):
        self.rng = rng or SYS_RNG
        self.seats = list(seats)
        self.pos = {s: 0 for s in self.seats}
        self.turn = self.seats[0]
        self.last = None
        self.winner = None
        self.log = "Roll the dice. Land exactly on 100 to win."

    def turn_seat(self):
        return self.turn

    def move(self, seat, mv):
        if self.winner is not None:
            raise GameError("over", "The game is over.")
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        if not (isinstance(mv, dict) and mv.get("a") == "roll"):
            raise GameError("illegal", "Roll the dice.")
        d = self.rng.randint(1, 6)
        name = self.LABELS[seat]
        start = self.pos[seat]
        np_ = start + d
        self.last = {"seat": seat, "value": d, "from": start}
        if np_ > 100:
            self.log = f"{name} rolled {d}: needs exactly {100 - start}."
            np_ = start
        else:
            msg = f"{name} rolled {d} to {np_}"
            if np_ in LADDERS:
                msg += f", climbed a ladder to {LADDERS[np_]}"
                np_ = LADDERS[np_]
            elif np_ in SNAKES:
                msg += f", slid down a snake to {SNAKES[np_]}"
                np_ = SNAKES[np_]
            self.log = msg + "."
        self.pos[seat] = np_
        if np_ == 100:
            self.winner = seat
            self.log = f"{name} reached 100 and wins!"
            return
        if d == 6:
            return                                      # a six rolls again
        self.turn = self._next(seat)

    def eliminate(self, seat):
        self._drop(seat)
        self.pos.pop(seat, None)

    def public(self):
        return {"pos": {str(s): self.pos[s] for s in self.seats}, "seats": list(self.seats), "turn": self.turn, "last": self.last, "log": self.log,
                "winner": self.winner, "ladders": {str(k): v for k, v in LADDERS.items()}, "snakes": {str(k): v for k, v in SNAKES.items()}}

    @classmethod
    def restore(cls, pub):
        try:
            seats = pub["seats"]
            if not _seat_list(seats, 0, 4) or not seats:
                raise ValueError
            g = cls(seats)
            for s in seats:
                p = pub["pos"][str(s)]
                if isinstance(p, bool) or not isinstance(p, int) or not 0 <= p <= 100:
                    raise ValueError
                g.pos[s] = p
            g.turn = pub["turn"] if pub["turn"] in seats else seats[0]
            w = pub.get("winner")
            g.winner = w if w in seats else None
            g.log = str(pub.get("log") or "")[:120]
            return g
        except (KeyError, TypeError, ValueError):
            raise GameError("bad_state", "Invalid game.")


# --------------------------------------------------------------------------- #
#  Business
# --------------------------------------------------------------------------- #
GROUPS = {   # colour: (cost of one house, [(name, price), ...])
    "brown": (50, [("Siliguri", 60), ("Durgapur", 60)]),
    "sky": (50, [("Gangtok", 100), ("Shillong", 100), ("Agartala", 120)]),
    "pink": (100, [("Bhubaneswar", 140), ("Ranchi", 140), ("Patna", 160)]),
    "orange": (100, [("Lucknow", 180), ("Jaipur", 180), ("Bhopal", 200)]),
    "red": (150, [("Chandigarh", 220), ("Indore", 220), ("Nagpur", 240)]),
    "yellow": (150, [("Ahmedabad", 260), ("Surat", 260), ("Pune", 280)]),
    "green": (200, [("Hyderabad", 300), ("Chennai", 300), ("Bengaluru", 320)]),
    "navy": (200, [("Delhi", 350), ("Mumbai", 400)]),
}
RENT_STEPS = (0.04, 0.2, 0.6, 1.8, 3.2, 4.5)       # rent with 0..5 houses as a share of the price (5 = hotel)


def _rents(price):
    return [max(2, int(round(price * k / 2.0)) * 2) for k in RENT_STEPS]


def _build_board():
    layout = ["go", ("brown", 0), "luck", ("brown", 1), ("tax", "Income Tax", 200), ("station", "Howrah Junction"), ("sky", 0), "luck", ("sky", 1), ("sky", 2),
              "jail", ("pink", 0), ("utility", "Power Board"), ("pink", 1), ("pink", 2), ("station", "Chennai Central"), ("orange", 0), "luck", ("orange", 1), ("orange", 2),
              "free", ("red", 0), "luck", ("red", 1), ("red", 2), ("station", "Mumbai CST"), ("yellow", 0), ("yellow", 1), ("utility", "Water Board"), ("yellow", 2),
              "gojail", ("green", 0), ("green", 1), "luck", ("green", 2), ("station", "New Delhi Junction"), "luck", ("navy", 0), ("tax", "Luxury Tax", 100), ("navy", 1)]
    board = []
    for item in layout:
        if item == "go":
            board.append({"type": "go", "name": "Start"})
        elif item == "luck":
            board.append({"type": "luck", "name": "Luck"})
        elif item == "jail":
            board.append({"type": "jail", "name": "Jail"})
        elif item == "free":
            board.append({"type": "free", "name": "Rest House"})
        elif item == "gojail":
            board.append({"type": "gojail", "name": "Go to Jail"})
        elif item[0] == "tax":
            board.append({"type": "tax", "name": item[1], "amount": item[2]})
        elif item[0] == "station":
            board.append({"type": "station", "name": item[1], "price": 200})
        elif item[0] == "utility":
            board.append({"type": "utility", "name": item[1], "price": 150})
        else:
            house, props = GROUPS[item[0]]
            name, price = props[item[1]]
            board.append({"type": "prop", "name": name, "group": item[0], "price": price, "house": house, "rent": _rents(price)})
    assert len(board) == 40
    return board


BOARD = _build_board()
GROUP_SQUARES = {}
for _i, _sq in enumerate(BOARD):
    if _sq["type"] == "prop":
        GROUP_SQUARES.setdefault(_sq["group"], []).append(_i)
STATIONS = [i for i, s in enumerate(BOARD) if s["type"] == "station"]
UTILITIES = [i for i, s in enumerate(BOARD) if s["type"] == "utility"]
JAIL, GOTO_JAIL, START_CASH, SALARY, JAIL_FINE = 10, 30, 1500, 200, 50

LUCK = (
    ("Advance to Start and collect 200.", "goto", 0),
    ("The bank pays you a dividend of 50.", "cash", 50),
    ("Hospital bill. Pay 100.", "cash", -100),
    ("Go directly to jail.", "jail", 0),
    ("Go back three squares.", "back", 3),
    ("You win the lottery. Collect 150.", "cash", 150),
    ("Pay 50 as a festival donation.", "cash", -50),
    ("Birthday! Collect 25 from every player.", "all", 25),
    ("Take a trip to Mumbai. Advance to Mumbai.", "goto", 39),
    ("School fees. Pay 75.", "cash", -75),
    ("Tax refund. Collect 20.", "cash", 20),
    ("Advance to Howrah Junction.", "goto", 5),
)


class Business(_Base):
    kind = "business"
    MIN, MAX = 2, 6
    LABELS = ("Saffron", "Teal", "Plum", "Olive", "Coral", "Slate")

    def __init__(self, seats, rng=None):
        self.rng = rng or SYS_RNG
        self.seats = list(seats)
        self.cash = {s: START_CASH for s in self.seats}
        self.pos = {s: 0 for s in self.seats}
        self.jail = {}                                  # seat -> failed attempts to roll doubles
        self.owner = [None] * 40
        self.houses = [0] * 40
        self.mort = [False] * 40
        self.turn = self.seats[0]
        self.phase = "roll"                             # roll | buy | debt | end
        self.again = False                              # rolled doubles: roll once more after this resolves
        self.doubles = 0
        self.dice = None
        self.debt = None                                # {"to": seat | None, "amount": n}
        self.after_debt = None                          # a move still to make once a jail fine has been paid
        self.trade = None                               # one open offer: {"from", "to", "give": [sq], "take": [sq], "gc", "tc"}
        self.votes = []                                 # seats that want to end the game (richest wins when everybody agrees)
        self.deck = list(range(len(LUCK)))
        self.rng.shuffle(self.deck)
        self.winner = None
        self.history = ["Roll the dice to start."]

    # ------------------------------------------------------------- helpers
    def say(self, text):
        self.history.append(text)
        del self.history[:-8]

    def name(self, seat):
        return self.LABELS[seat]

    def turn_seat(self):
        return self.turn

    def owns_group(self, seat, group):
        return all(self.owner[i] == seat for i in GROUP_SQUARES[group])

    def rent(self, sq, roll_total):
        info, owner = BOARD[sq], self.owner[sq]
        if info["type"] == "prop":
            h = self.houses[sq]
            return info["rent"][h] * (2 if h == 0 and self.owns_group(owner, info["group"]) else 1)
        if info["type"] == "station":
            n = sum(1 for i in STATIONS if self.owner[i] == owner and not self.mort[i])
            return 25 * 2 ** (n - 1)
        n = sum(1 for i in UTILITIES if self.owner[i] == owner and not self.mort[i])
        return roll_total * (4 if n == 1 else 10)

    def _worth(self, seat):
        """Cash plus everything that could be turned into cash: used to tell a debt from bankruptcy."""
        total = self.cash[seat]
        for i, o in enumerate(self.owner):
            if o == seat:
                info = BOARD[i]
                if not self.mort[i]:
                    total += info["price"] // 2
                total += self.houses[i] * (info.get("house", 0) // 2)
        return total

    def _charge(self, seat, amount, to=None):
        """Take money now or open a debt the player must settle (or go bankrupt)."""
        if amount <= 0:
            return True
        if self.cash[seat] >= amount:
            self.cash[seat] -= amount
            if to is not None and to in self.cash:
                self.cash[to] += amount
            return True
        self.debt = {"to": to, "amount": amount}
        self.phase = "debt"
        self.say(f"{self.name(seat)} owes {amount} and must raise cash.")
        return False

    def _after(self):
        """The turn's square has been dealt with."""
        if self.winner is not None:
            return
        if self.again and self.turn not in self.jail:
            self.phase = "roll"
        else:
            self.phase = "end"
        self.again = False

    # ------------------------------------------------------------- moves
    def move(self, seat, mv):
        if self.winner is not None:
            raise GameError("over", "The game is over.")
        a = mv.get("a") if isinstance(mv, dict) else None
        sq = mv.get("sq") if isinstance(mv, dict) else None
        if a in ("accept", "decline", "vote_end"):                  # these may come from a player whose turn it is not
            return self._side_action(seat if seat in self.seats else None, a)
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        if a == "offer":
            return self._offer(seat, mv)
        if a == "cancel":
            if not self.trade or self.trade["from"] != seat:
                raise GameError("illegal", "You have no open offer.")
            self.trade = None
            self.say(f"{self.name(seat)} withdrew the offer.")
            return None
        if a in ("build", "sell", "mortgage", "unmortgage"):
            if isinstance(sq, bool) or not isinstance(sq, int) or not 0 <= sq < 40 or self.owner[sq] != seat:
                raise GameError("illegal", "That is not your property.")
        if a == "roll":
            self._roll(seat)
        elif a == "pay_jail":
            if self.phase != "roll" or seat not in self.jail:
                raise GameError("illegal", "You are not in jail.")
            if self.cash[seat] < JAIL_FINE:
                raise GameError("illegal", "You cannot afford the fine.")
            self.cash[seat] -= JAIL_FINE
            del self.jail[seat]
            self.say(f"{self.name(seat)} paid {JAIL_FINE} and is out of jail.")
        elif a == "buy":
            if self.phase != "buy":
                raise GameError("illegal", "There is nothing to buy.")
            pos = self.pos[seat]
            price = BOARD[pos]["price"]
            if self.cash[seat] < price:
                raise GameError("illegal", "You cannot afford it.")
            self.cash[seat] -= price
            self.owner[pos] = seat
            self.say(f"{self.name(seat)} bought {BOARD[pos]['name']} for {price}.")
            self._after()
        elif a == "pass":
            if self.phase != "buy":
                raise GameError("illegal", "There is nothing to pass on.")
            self.say(f"{self.name(seat)} did not buy {BOARD[self.pos[seat]]['name']}.")
            self._after()
        elif a == "end":
            if self.phase != "end":
                raise GameError("illegal", "Finish your move first.")
            self._next_turn()
        elif a == "bankrupt":
            if self.phase != "debt":
                raise GameError("illegal", "You are not in debt.")
            if self._worth(seat) >= self.debt["amount"]:
                raise GameError("illegal", "You can still pay: sell houses or mortgage something.")
            self._bankrupt(seat)
        elif a in ("build", "sell", "mortgage", "unmortgage"):
            if self.phase not in ("roll", "end", "debt") or (a in ("build", "unmortgage") and self.phase == "debt"):
                raise GameError("illegal", "Not now.")
            getattr(self, "_" + a)(seat, sq)
            if self.phase == "debt" and self.cash[seat] >= self.debt["amount"]:
                self._settle_debt(seat)
        else:
            raise GameError("illegal", "That is not an action.")

    # ------------------------------------------------------------- trades and ending early
    def _offer(self, seat, mv):
        if self.phase not in ("roll", "end"):
            raise GameError("illegal", "Make offers before you roll or after your move.")
        if self.trade:
            raise GameError("illegal", "There is already an open offer.")
        to = mv.get("to")
        give, take = mv.get("give") or [], mv.get("take") or []
        gc, tc = mv.get("gc", 0), mv.get("tc", 0)
        ints = lambda v: isinstance(v, list) and len(v) <= 28 and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 40 for x in v) and len(set(v)) == len(v)
        if isinstance(to, bool) or to not in self.seats or to == seat or not ints(give) or not ints(take):
            raise GameError("illegal", "That is not a valid offer.")
        if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 or x > 10 ** 6 for x in (gc, tc)) or not (give or take or gc or tc):
            raise GameError("illegal", "That is not a valid offer.")
        self.trade = {"from": seat, "to": to, "give": list(give), "take": list(take), "gc": gc, "tc": tc}
        self._check_trade()
        self.say(f"{self.name(seat)} offered a trade to {self.name(to)}.")

    def _check_trade(self):
        t = self.trade
        problem = None
        if any(self.owner[i] != t["from"] for i in t["give"]) or any(self.owner[i] != t["to"] for i in t["take"]):
            problem = "Someone no longer owns a property in the offer."
        elif any(self.houses[i] for i in t["give"] + t["take"]) or any(self._group_of(i) and any(self.houses[j] for j in GROUP_SQUARES[self._group_of(i)]) for i in t["give"] + t["take"]):
            problem = "Sell the houses on a colour before trading it."
        elif self.cash[t["from"]] < t["gc"] or self.cash[t["to"]] < t["tc"]:
            problem = "Someone does not have the cash in the offer."
        if problem:
            self.trade = None
            raise GameError("illegal", problem)

    def _side_action(self, seat, a):
        if seat is None:
            raise GameError("illegal", "You are not playing.")
        if a == "vote_end":
            if seat not in self.votes:
                self.votes.append(seat)
                self.say(f"{self.name(seat)} wants to end the game ({len(self.votes)}/{len(self.seats)}).")
            if all(s in self.votes for s in self.seats):
                self.winner = max(self.seats, key=lambda s: (self._worth(s), -s))
                self.say(f"Everybody agreed to end it: {self.name(self.winner)} is richest and wins.")
            return None
        t = self.trade
        if not t or t["to"] != seat:
            raise GameError("illegal", "There is no offer for you.")
        if a == "decline":
            self.trade = None
            self.say(f"{self.name(seat)} declined the offer.")
            return None
        self._check_trade()
        for i in t["give"]:
            self.owner[i] = t["to"]
        for i in t["take"]:
            self.owner[i] = t["from"]
        self.cash[t["from"]] += t["tc"] - t["gc"]
        self.cash[t["to"]] += t["gc"] - t["tc"]
        self.say(f"{self.name(t['from'])} and {self.name(seat)} made a trade.")
        self.trade = None
        return None

    def _roll(self, seat):
        if self.phase != "roll":
            raise GameError("illegal", "You cannot roll now.")
        d1, d2 = self.rng.randint(1, 6), self.rng.randint(1, 6)
        self.dice = [d1, d2]
        dbl = d1 == d2
        if seat in self.jail:
            if dbl:
                del self.jail[seat]
                self.say(f"{self.name(seat)} rolled doubles and is out of jail.")
                dbl = False                                  # leaving jail with doubles does not give another throw
            else:
                self.jail[seat] += 1
                if self.jail[seat] >= 3:
                    del self.jail[seat]
                    self.say(f"{self.name(seat)} failed a third time and pays the {JAIL_FINE} fine.")
                    if not self._charge(seat, JAIL_FINE):
                        self.after_debt = ("move", d1 + d2)
                        return
                else:
                    self.say(f"{self.name(seat)} rolled {d1} and {d2}: still in jail.")
                    self.phase = "end"
                    return
        else:
            self.doubles = self.doubles + 1 if dbl else 0
            if self.doubles == 3:
                self.say(f"{self.name(seat)} rolled doubles three times and goes to jail.")
                self._send_to_jail(seat)
                return
        self.again = dbl
        self._advance(seat, d1 + d2)

    def _advance(self, seat, steps):
        old = self.pos[seat]
        new = (old + steps) % 40
        if new < old:
            self.cash[seat] += SALARY
            self.say(f"{self.name(seat)} passed Start and collected {SALARY}.")
        self.pos[seat] = new
        self._land(seat, steps)

    def _send_to_jail(self, seat):
        self.pos[seat] = JAIL
        self.jail[seat] = 0
        self.doubles = 0
        self.again = False
        self.phase = "end"

    def _land(self, seat, steps):
        sq = self.pos[seat]
        info = BOARD[sq]
        t = info["type"]
        self.say(f"{self.name(seat)} landed on {info['name']}.")
        if t in ("prop", "station", "utility"):
            o = self.owner[sq]
            if o is None:
                self.phase = "buy"
                return
            if o != seat and not self.mort[sq]:
                amount = self.rent(sq, sum(self.dice) if self.dice else steps)
                self.say(f"{self.name(seat)} pays {amount} rent to {self.name(o)}.")
                if not self._charge(seat, amount, o):
                    return
        elif t == "tax":
            self.say(f"{self.name(seat)} pays {info['amount']} {info['name']}.")
            if not self._charge(seat, info["amount"]):
                return
        elif t == "gojail":
            self.say(f"{self.name(seat)} goes to jail.")
            self._send_to_jail(seat)
            return
        elif t == "luck":
            self._luck(seat)
            return
        self._after()

    def _luck(self, seat):
        idx = self.deck.pop(0)
        self.deck.append(idx)
        text, kind, val = LUCK[idx]
        self.say("Luck: " + text)
        if kind == "cash":
            if val > 0:
                self.cash[seat] += val
            elif not self._charge(seat, -val):
                return
        elif kind == "all":
            for o in self.seats:
                if o != seat:
                    take = min(val, self.cash[o])
                    self.cash[o] -= take
                    self.cash[seat] += take
        elif kind == "jail":
            self._send_to_jail(seat)
            return
        elif kind == "goto":
            if val < self.pos[seat]:
                self.cash[seat] += SALARY
            self.pos[seat] = val
            if val != 0:
                self._land(seat, 0)
                return
        elif kind == "back":
            self.pos[seat] = (self.pos[seat] - val) % 40
            self._land(seat, 0)
            return
        self._after()

    # ------------------------------------------------------------- property management
    def _group_of(self, sq):
        info = BOARD[sq]
        return info.get("group") if info["type"] == "prop" else None

    def _build(self, seat, sq):
        g = self._group_of(sq)
        info = BOARD[sq]
        if not g or not self.owns_group(seat, g):
            raise GameError("illegal", "You need every property of the colour first.")
        if any(self.mort[i] for i in GROUP_SQUARES[g]):
            raise GameError("illegal", "Unmortgage the whole set first.")
        if self.houses[sq] >= 5:
            raise GameError("illegal", "There is already a hotel.")
        if self.houses[sq] > min(self.houses[i] for i in GROUP_SQUARES[g]):
            raise GameError("illegal", "Build evenly: add to the other properties first.")
        if self.cash[seat] < info["house"]:
            raise GameError("illegal", "You cannot afford it.")
        self.cash[seat] -= info["house"]
        self.houses[sq] += 1
        self.say(f"{self.name(seat)} built {'a hotel' if self.houses[sq] == 5 else 'a house'} on {info['name']}.")

    def _sell(self, seat, sq):
        g = self._group_of(sq)
        if not g or self.houses[sq] == 0:
            raise GameError("illegal", "There is nothing to sell.")
        if self.houses[sq] < max(self.houses[i] for i in GROUP_SQUARES[g]):
            raise GameError("illegal", "Sell evenly: start with the most built-up property.")
        self.houses[sq] -= 1
        self.cash[seat] += BOARD[sq]["house"] // 2
        self.say(f"{self.name(seat)} sold a house on {BOARD[sq]['name']}.")

    def _mortgage(self, seat, sq):
        g = self._group_of(sq)
        if self.mort[sq]:
            raise GameError("illegal", "Already mortgaged.")
        if g and any(self.houses[i] for i in GROUP_SQUARES[g]):
            raise GameError("illegal", "Sell the houses of that colour first.")
        self.mort[sq] = True
        self.cash[seat] += BOARD[sq]["price"] // 2
        self.say(f"{self.name(seat)} mortgaged {BOARD[sq]['name']}.")

    def _unmortgage(self, seat, sq):
        if not self.mort[sq]:
            raise GameError("illegal", "It is not mortgaged.")
        cost = int(BOARD[sq]["price"] // 2 * 1.1)
        if self.cash[seat] < cost:
            raise GameError("illegal", f"It costs {cost} to unmortgage.")
        self.cash[seat] -= cost
        self.mort[sq] = False
        self.say(f"{self.name(seat)} unmortgaged {BOARD[sq]['name']}.")

    # ------------------------------------------------------------- debt, bankruptcy, turns
    def _settle_debt(self, seat):
        debt, self.debt = self.debt, None
        self.cash[seat] -= debt["amount"]
        if debt["to"] is not None and debt["to"] in self.cash:
            self.cash[debt["to"]] += debt["amount"]
        self.say(f"{self.name(seat)} paid {debt['amount']}.")
        pending = getattr(self, "after_debt", None)
        self.after_debt = None
        if pending and pending[0] == "move":
            self.again = False
            self.phase = "roll"
            self._advance(seat, pending[1])
        else:
            self._after()

    def _bankrupt(self, seat):
        to = (self.debt or {}).get("to")
        heir = to if to in self.cash and to != seat else None
        for i, o in enumerate(self.owner):
            if o == seat:
                self.owner[i] = heir
                self.houses[i] = 0
                if heir is None:
                    self.mort[i] = False
        if heir is not None:
            self.cash[heir] += max(0, self.cash[seat])
        self.say(f"{self.name(seat)} is bankrupt{' to ' + self.name(heir) if heir is not None else ''}.")
        self.debt = None
        self.after_debt = None
        self.eliminate(seat, quiet=True)

    def eliminate(self, seat, quiet=False):
        if seat not in self.seats:
            return
        if not quiet:
            for i, o in enumerate(self.owner):
                if o == seat:
                    self.owner[i], self.houses[i], self.mort[i] = None, 0, False
            self.say(f"{self.name(seat)} left the game.")
            self.debt = None if self.turn == seat else self.debt
        self.cash.pop(seat, None)
        self.pos.pop(seat, None)
        self.jail.pop(seat, None)
        if self.trade and seat in (self.trade["from"], self.trade["to"]):
            self.trade = None
        self.votes = [v for v in self.votes if v != seat]
        self._drop(seat)

    def _fresh_turn(self):
        self.phase, self.again, self.doubles, self.dice = "roll", False, 0, None

    def _next_turn(self):
        self.turn = self._next(self.turn)
        self._fresh_turn()
        self.say(f"{self.name(self.turn)}'s turn.")

    # ------------------------------------------------------------- state
    def public(self):
        return {"board": BOARD, "seats": list(self.seats), "cash": {str(s): self.cash[s] for s in self.seats}, "pos": {str(s): self.pos[s] for s in self.seats},
                "jail": {str(s): n for s, n in self.jail.items()}, "owner": self.owner, "houses": self.houses, "mort": self.mort,
                "turn": self.turn, "phase": self.phase, "dice": self.dice, "again": self.again, "debt": self.debt, "winner": self.winner,
                "trade": self.trade, "votes": list(self.votes), "log": list(self.history), "worth": {str(s): self._worth(s) for s in self.seats}}

    @classmethod
    def restore(cls, pub):
        try:
            seats = pub["seats"]
            if not _seat_list(seats, 0, 6) or not seats:
                raise ValueError
            g = cls(seats)
            for s in seats:
                c, p = pub["cash"][str(s)], pub["pos"][str(s)]
                if not (isinstance(c, int) and -10 ** 6 < c < 10 ** 7 and isinstance(p, int) and 0 <= p < 40):
                    raise ValueError
                g.cash[s], g.pos[s] = c, p
            g.jail = {int(k): v for k, v in (pub.get("jail") or {}).items() if int(k) in seats and isinstance(v, int) and 0 <= v <= 3}
            owner, houses, mort = pub["owner"], pub["houses"], pub["mort"]
            if not (len(owner) == 40 and len(houses) == 40 and len(mort) == 40):
                raise ValueError
            g.owner = [o if o in seats else None for o in owner]
            g.houses = [h if isinstance(h, int) and 0 <= h <= 5 else 0 for h in houses]
            g.mort = [bool(m) for m in mort]
            g.turn = pub["turn"] if pub["turn"] in seats else seats[0]
            g.phase = pub["phase"] if pub["phase"] in ("roll", "buy", "debt", "end") else "roll"
            d = pub.get("dice")
            g.dice = d if isinstance(d, list) and len(d) == 2 and all(isinstance(x, int) and 1 <= x <= 6 for x in d) else None
            g.again = bool(pub.get("again"))
            debt = pub.get("debt")
            g.debt = {"to": debt.get("to") if debt.get("to") in seats else None, "amount": int(debt["amount"])} if isinstance(debt, dict) and isinstance(debt.get("amount"), int) and debt["amount"] > 0 else None
            if g.phase == "debt" and not g.debt:
                g.phase = "end"
            tr = pub.get("trade")
            g.trade = tr if isinstance(tr, dict) and tr.get("from") in seats and tr.get("to") in seats else None
            g.votes = [v for v in (pub.get("votes") or []) if v in seats]
            w = pub.get("winner")
            g.winner = w if w in seats else None
            g.history = [str(x)[:140] for x in (pub.get("log") or [])] or g.history
            return g
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GameError("bad_state", "Invalid game.")


ENGINES = {"ludo": Ludo, "snakes": SnakesLadders, "business": Business}


# --------------------------------------------------------------------------- #
#  The table
# --------------------------------------------------------------------------- #
class PartySession:
    """Same outward shape as games.GameSession (so rooms.py treats both alike), but with MAX seats and a "begin" step."""

    def __init__(self, kind, engine=None):
        if kind not in ENGINES:
            raise GameError("bad_game", "Unknown game.")
        self.kind = kind
        self.cls = ENGINES[kind]
        self.seats = [None] * self.cls.MAX
        self.engine = engine
        self.ended = None
        self.draw_offer = None
        self.moves = 0
        self.rev = 0
        self.id = secrets.token_hex(4)
        self.wins = [0] * self.cls.MAX

    # -- seats
    def seat_of(self, mid):
        return self.seats.index(mid) if mid in self.seats else None

    def sit(self, mid, seat=None):
        if self.engine is not None:
            raise GameError("started", "The game has already started.")
        if self.seat_of(mid) is not None:
            raise GameError("already_seated", "You are already playing.")
        if not (isinstance(seat, int) and not isinstance(seat, bool) and 0 <= seat < len(self.seats)):
            seat = next((i for i, m in enumerate(self.seats) if m is None), None)
        if seat is None or self.seats[seat] is not None:
            raise GameError("seat_taken", "That seat is taken.")
        self.seats[seat] = mid
        self.rev += 1
        return seat

    def stand(self, mid):
        s = self.seat_of(mid)
        if s is None:
            return
        self.seats[s] = None
        self.rev += 1

    def host_seat(self):
        return next((i for i, m in enumerate(self.seats) if m is not None), None)

    def begin(self, mid):
        if self.engine is not None:
            raise GameError("started", "The game has already started.")
        if self.seat_of(mid) != self.host_seat():
            raise GameError("not_host", "Only the first player at the table can start the game.")
        taken = [i for i, m in enumerate(self.seats) if m is not None]
        if len(taken) < self.cls.MIN:
            raise GameError("waiting", f"At least {self.cls.MIN} players are needed.")
        self.engine = self.cls(taken)
        self.rev += 1

    # -- state
    def status(self):
        if self.engine is None:
            return "waiting"
        return "over" if (self.ended or self.engine.outcome()) else "playing"

    def result(self):
        out = self.ended or (self.engine.outcome() if self.engine else None)
        return {"reason": out[0], "winner": out[1]} if out else None

    def move(self, mid, mv):
        seat = self.seat_of(mid)
        if seat is None:
            raise GameError("not_seated", "Take a seat to play.")
        if self.engine is None:
            raise GameError("waiting", "The game has not started.")
        if self.status() == "over":
            raise GameError("over", "This game is over.")
        self.engine.move(seat, mv)
        self.moves += 1
        self.rev += 1
        if self.engine.outcome():
            self._tally()

    def resign(self, mid):
        """Leaving a running game: the player drops out; the last one standing wins."""
        seat = self.seat_of(mid)
        if seat is None or self.status() != "playing":
            raise GameError("illegal", "Nothing to leave.")
        self.engine.eliminate(seat)
        self.moves += 1
        self.rev += 1
        if self.engine.outcome():
            self._tally()
        elif not any(not bots_mod.is_bot(self.seats[s]) for s in self.engine.seats if self.seats[s] is not None):
            # the last person at the table has left: bots never play on for an empty room
            self.ended = ("abandoned", None)

    def offer_draw(self, mid):
        raise GameError("illegal", "There are no draws in this game.")

    def answer_draw(self, mid, accept):
        raise GameError("illegal", "There are no draws in this game.")

    def _tally(self):
        out = self.result()
        if out and isinstance(out["winner"], int) and 0 <= out["winner"] < len(self.wins):
            self.wins[out["winner"]] += 1

    def public(self, names=None):
        names = names or {}
        playing = list(self.engine.seats) if self.engine else []
        return {"id": self.id, "kind": self.kind, "title": TITLES[self.kind], "party": True, "labels": list(self.cls.LABELS[: self.cls.MAX]),
                "seats": list(self.seats), "names": [names.get(m) for m in self.seats], "status": self.status(),
                "turn": self.engine.turn_seat() if self.engine and self.status() == "playing" else None, "host": self.host_seat(), "min": self.cls.MIN,
                "active": playing, "result": self.result(), "drawOffer": None, "moves": self.moves, "rev": self.rev, "wins": list(self.wins),
                "state": self.engine.public() if self.engine else None}

    def rematch(self):
        g = PartySession(self.kind)
        g.seats = list(self.seats)
        g.wins = list(self.wins)
        taken = [i for i, m in enumerate(g.seats) if m is not None]
        if len(taken) >= self.cls.MIN:
            g.engine = self.cls(taken)
        return g

    @classmethod
    def restore(cls, pub, members):
        if not isinstance(pub, dict) or pub.get("kind") not in ENGINES:
            raise GameError("bad_state", "Invalid game.")
        kind = pub["kind"]
        engine = ENGINES[kind].restore(pub["state"]) if isinstance(pub.get("state"), dict) else None
        g = cls(kind, engine)
        seats = pub.get("seats")
        if isinstance(seats, list) and len(seats) == g.cls.MAX:
            g.seats = [s if isinstance(s, str) and (s in members or bots_mod.is_bot(s)) else None for s in seats]
        if isinstance(pub.get("id"), str) and re.match(r"^[0-9a-f]{8}$", pub["id"]):
            g.id = pub["id"]
        wins = pub.get("wins")
        if isinstance(wins, list) and len(wins) == g.cls.MAX and all(isinstance(x, int) and 0 <= x < 10 ** 4 for x in wins):
            g.wins = wins
        mv = pub.get("moves")
        g.moves = mv if isinstance(mv, int) and 0 <= mv < 10 ** 5 else 0
        return g
