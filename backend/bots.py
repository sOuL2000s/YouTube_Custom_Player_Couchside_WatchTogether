"""Computer opponents for Watch Together games.

A bot is a seat held by a synthetic member id, "bot:<level>:<hex>". It is never a
websocket member, so rooms.py drives it by calling step(). Levels:

  easy    random legal moves; in Business, cautious buying and no trade acceptance
  medium  looks one move ahead with the position evaluation
  hard    alpha-beta search with iterative deepening inside a time budget

candidates() returns the bot's options best first. step() tries them in order and
applies the first one the game accepts, so an unexpected rejection falls through to
the next option instead of stalling the game.

This module imports nothing from games.py or party.py at load time (games.py imports
this module), so those are imported inside the functions that need them.
"""
import copy
import random
import secrets
import time

LEVELS = ("easy", "medium", "hard")
PREFIX = "bot:"
SEARCH_BUDGET = 0.8              # seconds the hard level may spend on one decision
MAX_DEPTH = {"chess": 2, "connect4": 4, "tictactoe": 6, "reversi": 3, "checkers": 3, "dots": 3}
WIN = 10000.0
INF = float("inf")


class _Timeout(Exception):
    pass


# ------------------------------------------------------------------ identity
def is_bot(mid):
    return isinstance(mid, str) and mid.startswith(PREFIX)


def make_id(level):
    if level not in LEVELS:
        raise ValueError(f"unknown bot level: {level!r}")
    return f"{PREFIX}{level}:{secrets.token_hex(3)}"


def level_of(mid):
    if not is_bot(mid):
        return None
    parts = mid.split(":")
    return parts[1] if len(parts) == 3 and parts[1] in LEVELS else None


def display_name(mid):
    level = level_of(mid)
    return f"{level.capitalize()} bot" if level else ""


def delay():
    """Pause before a bot moves, so its turn is visible to people watching."""
    return random.uniform(0.6, 1.2)


# ------------------------------------------------------------ public entry
def candidates(session, seat, level, rng=random):
    """Ordered actions for the bot in `seat`: ("move", value) or ("draw", accept)."""
    if hasattr(session, "bot_moves"):                       # social.py: the game knows best what fits
        return [("move", mv) for mv in session.bot_moves(seat, level, rng)]
    if session.kind in ("ludo", "snakes", "business"):
        return _party(session, seat, level, rng)
    return _two_seat(session, seat, level, rng)


def step(session, rng=random):
    """Apply one action for the first bot that has a legal one. True if the game changed."""
    from games import GameError       # imported here: games.py imports this module
    if session.status() != "playing":
        return False
    for seat, mid in enumerate(session.seats):
        level = level_of(mid)
        if level is None:
            continue
        for kind, value in candidates(session, seat, level, rng):
            try:
                if kind == "draw":
                    session.answer_draw(mid, value)
                else:
                    session.move(mid, value)
            except GameError:
                continue
            return True
    return False


# ------------------------------------------------------- two-seat games
def _two_seat(session, seat, level, rng):
    eng = session.engine
    out = []
    playing = session.status() == "playing"
    offer = getattr(session, "draw_offer", None)
    if playing and offer is not None and offer != seat:
        out.append(("draw", _draw_accept(session.kind, eng, seat, level, rng)))
    if not playing or eng.turn_seat() != seat:
        return out
    moves = _legal(session.kind, eng, seat)
    out += [("move", mv) for mv in _rank(session.kind, eng, seat, moves, level, rng)]
    return out


def _legal(kind, eng, seat):
    if kind == "chess":
        return eng.legal_uci()
    if kind == "connect4":
        return eng.legal_cols()
    if kind == "tictactoe":
        return [] if eng.over else [i for i, c in enumerate(eng.cells) if not c]
    if kind == "reversi":
        return eng.legal_for(seat)
    if kind == "checkers":
        return [{"from": a, "to": b} for a, b, _ in eng.legal_full(seat)]
    if kind == "dots":
        out = [{"t": "h", "r": r, "c": c} for r in range(eng.R + 1) for c in range(eng.C) if not eng.h[r][c]]
        out += [{"t": "v", "r": r, "c": c} for r in range(eng.R) for c in range(eng.C + 1) if not eng.v[r][c]]
        return out
    return []


def _child(kind, eng, seat, mv):
    child = copy.deepcopy(eng)
    try:
        child.move(seat, mv)
    except Exception:                 # an illegal line in search is simply skipped
        return None
    return child


_LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
_CHESS_VALUE = {"P": 1.0, "N": 3.0, "B": 3.2, "R": 5.0, "Q": 9.0, "K": 0.0}


def _evaluate(kind, eng, seat):
    """Static score from `seat`'s point of view: positive is good for that seat."""
    if kind == "chess":
        s = 0.0
        for p in eng.board:
            if p:
                v = _CHESS_VALUE.get(p.upper(), 0.0)
                s += v if p.isupper() == (seat == 0) else -v
        return s
    if kind == "tictactoe":
        me = "X" if seat == 0 else "O"
        op = "O" if seat == 0 else "X"
        s = 0.0
        for a, b, c in _LINES:
            cells = (eng.cells[a], eng.cells[b], eng.cells[c])
            m, t = cells.count(me), cells.count(op)
            if t == 0 and m:
                s += m * m
            elif m == 0 and t:
                s -= t * t
        return s
    if kind == "connect4":
        me = "R" if seat == 0 else "Y"
        op = "Y" if seat == 0 else "R"
        rows, cols = eng.ROWS, eng.COLS
        weight = {1: 1.0, 2: 5.0, 3: 25.0}
        s = 0.0
        for r in range(rows):
            for c in range(cols):
                for dr, dc in ((0, 1), (1, 0), (1, 1), (-1, 1)):
                    er, ec = r + 3 * dr, c + 3 * dc
                    if not (0 <= er < rows and 0 <= ec < cols):
                        continue
                    window = [eng.grid[r + k * dr][c + k * dc] for k in range(4)]
                    m, t = window.count(me), window.count(op)
                    if m and not t:
                        s += weight.get(m, 0.0)
                    elif t and not m:
                        s -= weight.get(t, 0.0)
        centre = cols // 2
        s += 3 * sum(1 for r in range(rows) if eng.grid[r][centre] == me)
        s -= 3 * sum(1 for r in range(rows) if eng.grid[r][centre] == op)
        return s
    if kind == "reversi":
        me, op = eng._me(seat), eng._me(1 - seat)
        s = 0.0
        for i, cell in enumerate(eng.cells):
            if not cell:
                continue
            w = 8.0 if i in (0, 7, 56, 63) else 1.0
            s += w if cell == me else -w if cell == op else 0.0
        return s
    if kind == "checkers":
        s = 0.0
        for p in eng.b:
            if not p or p == ".":
                continue
            v = 1.6 if p.isupper() else 1.0
            s += v if eng._mine(p, seat) else -v
        return s
    if kind == "dots":
        return float(sum(1 for o in eng.owner if o == seat) - sum(1 for o in eng.owner if o == 1 - seat))
    return 0.0


def _terminal(res, seat, depth):
    winner = res[1]
    if winner is None:
        return 0.0
    return WIN + depth if winner == seat else -WIN - depth


def _alphabeta(kind, eng, seat, depth, alpha, beta, deadline):
    res = eng.outcome()
    if res:
        return _terminal(res, seat, depth)
    if depth <= 0:
        return _evaluate(kind, eng, seat)
    if time.monotonic() > deadline:
        raise _Timeout()
    mover = eng.turn_seat()
    moves = _legal(kind, eng, mover)
    if not moves:
        return _evaluate(kind, eng, seat)
    maximizing = mover == seat
    best = -INF if maximizing else INF
    for mv in moves:
        child = _child(kind, eng, mover, mv)
        if child is None:
            continue
        v = _alphabeta(kind, child, seat, depth - 1, alpha, beta, deadline)
        if maximizing:
            best = max(best, v)
            alpha = max(alpha, v)
        else:
            best = min(best, v)
            beta = min(beta, v)
        if alpha >= beta:
            break
    return _evaluate(kind, eng, seat) if best in (INF, -INF) else best


def _rank(kind, eng, seat, moves, level, rng):
    """Moves ordered best first. Easy shuffles; medium looks one ply ahead;
    hard deepens while the time budget lasts, keeping the last finished depth."""
    moves = list(moves)
    rng.shuffle(moves)                # random tie-break before the stable sort below
    if level == "easy" or not moves:
        return moves
    max_depth = 1 if level == "medium" else MAX_DEPTH.get(kind, 2)
    budget_end = time.monotonic() + SEARCH_BUDGET
    for d in range(1, max_depth + 1):
        deadline = budget_end if d > 1 else INF
        try:
            scored = []
            for mv in moves:
                child = _child(kind, eng, seat, mv)
                if child is None:
                    scored.append((-INF, mv))
                    continue
                scored.append((_alphabeta(kind, child, seat, d - 1, -INF, INF, deadline), mv))
        except _Timeout:
            break
        scored.sort(key=lambda t: t[0], reverse=True)
        moves = [mv for _, mv in scored]
        if abs(scored[0][0]) >= WIN:          # a forced win or loss is found; deeper search will not change it
            break
    return moves


def _draw_accept(kind, eng, seat, level, rng):
    if level == "easy":
        return rng.random() < 0.25
    margin = -2.0 if level == "medium" else -0.5
    return _evaluate(kind, eng, seat) < margin


# ------------------------------------------------------------- party games
def _party(session, seat, level, rng):
    eng = session.engine
    if eng is None or getattr(eng, "winner", None) is not None:
        return []
    if session.kind == "ludo":
        return _ludo(eng, seat, level, rng)
    if session.kind == "snakes":
        return [("move", {"a": "roll"})] if eng.turn == seat else []
    return _business(eng, seat, level, rng)


def _ludo(eng, seat, level, rng):
    if eng.turn != seat:
        return []
    if eng.dice is None:
        return [("move", {"a": "roll"})]
    tokens = eng.legal_tokens(seat, eng.dice)
    scored = sorted(((_ludo_score(eng, seat, i, eng.dice, level, rng), i) for i in tokens), reverse=True)
    return [("move", {"a": "move", "token": i}) for _, i in scored]


def _ludo_score(eng, seat, token, dice, level, rng):
    if level == "easy":
        return rng.random()
    p = eng.tok[seat][token]
    new = 0 if p == -1 else p + dice
    s = rng.random() * 0.1
    if p == -1:
        s += 3                        # bringing a token out
    if new >= eng.HOME:
        s += 6                        # reaching home
    else:
        s += 0.05 * new
    if new <= 50:
        target = eng.square(seat, new)
        opp = [eng.square(o, q) for o in eng.seats if o != seat for q in eng.tok[o] if 0 <= q <= 50]
        if target in opp:
            s += 8                    # capture
        if level == "hard":
            s -= 2 * sum(1 for o in opp if 1 <= (target - o) % 52 <= 6)   # stay out of reach of opponents
    return s


def _business(eng, seat, level, rng):
    import party as P
    t = eng.trade
    if t and t["to"] == seat:
        gain = _trade_gain(t, P)
        accept = (level == "medium" and gain >= 0) or (level == "hard" and gain >= 40)
        return [("move", {"a": "accept" if accept else "decline"})]
    if eng.phase == "debt" and eng.turn == seat and eng.debt:
        return _debt_options(eng, seat, P)
    if eng.turn != seat:
        return []
    out = []
    if eng.phase == "roll":
        if seat in eng.jail and eng.cash[seat] >= P.JAIL_FINE and (level != "easy" or rng.random() < 0.5):
            out.append(("move", {"a": "pay_jail"}))
        out.append(("move", {"a": "roll"}))
    elif eng.phase == "buy":
        pos = eng.pos[seat]
        if eng.cash[seat] >= P.BOARD[pos]["price"] and _wants(eng, seat, pos, level, rng, P):
            out.append(("move", {"a": "buy"}))
        out.append(("move", {"a": "pass"}))
    elif eng.phase == "end":
        out += [("move", {"a": "build", "sq": sq}) for sq in _build_sites(eng, seat, level, P)]
        out.append(("move", {"a": "end"}))
    return out


def _trade_gain(t, P):
    """Value the bot (the offer's recipient) would gain: properties and cash received minus given."""
    def worth(squares):
        return sum(P.BOARD[i].get("price", 0) for i in squares)
    return (worth(t["give"]) + t["gc"]) - (worth(t["take"]) + t["tc"])


def _wants(eng, seat, pos, level, rng, P):
    if level == "easy":
        return rng.random() < 0.5
    info = P.BOARD[pos]
    left = eng.cash[seat] - info["price"]
    group = info.get("group")
    completes = bool(group) and all(eng.owner[j] == seat for j in P.GROUP_SQUARES.get(group, []) if j != pos)
    return left >= (150 if level == "medium" else 120) or completes


def _debt_options(eng, seat, P):
    if eng._worth(seat) < eng.debt["amount"]:
        return [("move", {"a": "bankrupt"})]
    sells, mortgages = [], []
    for sq in range(40):
        if eng.owner[sq] != seat:
            continue
        if eng.houses[sq]:
            sells.append(sq)
        elif not eng.mort[sq]:
            mortgages.append((-P.BOARD[sq].get("price", 0), sq))
    return ([("move", {"a": "sell", "sq": sq}) for sq in sells]
            + [("move", {"a": "mortgage", "sq": sq}) for _, sq in sorted(mortgages)])


def _build_sites(eng, seat, level, P):
    reserve = {"medium": 300, "hard": 200}.get(level)
    if reserve is None:
        return []
    sites = []
    for sq in range(40):
        info = P.BOARD[sq]
        group = info.get("group")
        if not group or eng.owner[sq] != seat or eng.houses[sq] >= 5 or eng.mort[sq]:
            continue
        if not eng.owns_group(seat, group):
            continue
        cost = info.get("house", 0)
        if cost and eng.cash[seat] - cost >= reserve:
            sites.append((cost, sq))
    return [sq for _, sq in sorted(sites)]
