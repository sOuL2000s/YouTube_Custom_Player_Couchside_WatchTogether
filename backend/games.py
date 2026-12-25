"""Board games for rooms: Chess, Connect Four, Tic-Tac-Toe and Reversi.

The server is the referee. It owns the position, checks every move against the rules and tells everybody the new
position (together with the list of legal moves, so browsers never need a rules engine and nobody can cheat or drift
out of sync). Each room has at most one game; two people sit at the board, everyone else watches.

    GameSession       seats, whose turn it is, resign / draw offers, result  -> rooms.py talks to this
    Chess             complete rules: castling, en passant, promotion, check / mate / stalemate, insufficient material,
                      threefold repetition, 75-move rule
    ConnectFour, TicTacToe, Reversi    small and complete

Public state is plain JSON (also used to bring a game back after the free host restarted the server).
"""
import re
import bots as bots_mod
import secrets
from collections import Counter

KINDS = ("chess", "connect4", "tictactoe", "reversi", "checkers", "dots")
PARTY_KINDS = ("ludo", "snakes", "business")                       # three or more seats: see party.py
SOCIAL_KINDS = ("draw", "phone", "lastcard", "agents", "charades", "imposter")   # hidden words and cards, rounds by the clock: see social.py
TITLES = {"chess": "Chess", "connect4": "Connect Four", "tictactoe": "Tic-Tac-Toe", "reversi": "Reversi", "checkers": "Checkers", "dots": "Dots and Boxes",
          "ludo": "Ludo", "snakes": "Snakes and Ladders", "business": "Business",
          "draw": "Draw and Guess", "phone": "Sketch Phone", "lastcard": "Last Card", "agents": "Word Agents", "charades": "Dumb Charades", "imposter": "Imposter"}


class GameError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


# --------------------------------------------------------------------------- #
#  Chess
# --------------------------------------------------------------------------- #
FILES = "abcdefgh"
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
KNIGHT = ((-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1))
KING = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
BISHOP = ((-1, -1), (-1, 1), (1, -1), (1, 1))
ROOK = ((-1, 0), (1, 0), (0, -1), (0, 1))
UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")


def sq_name(i):
    return f"{FILES[i % 8]}{8 - i // 8}"          # index 0 = a8 ... 63 = h1 (FEN order)


def sq_index(name):
    return (8 - int(name[1])) * 8 + FILES.index(name[0])


def _is_white(p):
    return p.isupper()


class Chess:
    kind = "chess"
    seats_labels = ("White", "Black")

    def __init__(self, fen=START_FEN):
        self.history = []                 # SAN of every move
        self.last = None                  # (from, to) of the last move
        self.reps = Counter()
        self.load_fen(fen)
        self.reps[self._rep_key()] += 1
        self.over = None                  # None | ("checkmate"|"stalemate"|"insufficient"|"repetition"|"fifty", winner_seat|None)
        self._update_over()

    # ---- position -------------------------------------------------------
    def load_fen(self, fen):
        parts = fen.split()
        if len(parts) < 4:
            raise GameError("bad_state", "Invalid position.")
        rows = parts[0].split("/")
        if len(rows) != 8:
            raise GameError("bad_state", "Invalid position.")
        board = []
        for row in rows:
            n = 0
            for ch in row:
                if ch.isdigit():
                    board.extend([""] * int(ch))
                    n += int(ch)
                elif ch in "pnbrqkPNBRQK":
                    board.append(ch)
                    n += 1
                else:
                    raise GameError("bad_state", "Invalid position.")
            if n != 8:
                raise GameError("bad_state", "Invalid position.")
        if board.count("K") != 1 or board.count("k") != 1:
            raise GameError("bad_state", "Invalid position.")
        self.board = board
        self.white = parts[1] == "w"
        self.castle = {c for c in parts[2] if c in "KQkq"}
        self.ep = sq_index(parts[3]) if re.match(r"^[a-h][36]$", parts[3]) else None
        self.half = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
        self.full = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 1

    def fen(self):
        rows = []
        for r in range(8):
            row, empty = "", 0
            for c in range(8):
                p = self.board[r * 8 + c]
                if p:
                    row += (str(empty) if empty else "") + p
                    empty = 0
                else:
                    empty += 1
            rows.append(row + (str(empty) if empty else ""))
        cast = "".join(c for c in "KQkq" if c in self.castle) or "-"
        ep = sq_name(self.ep) if self.ep is not None else "-"
        return f"{'/'.join(rows)} {'w' if self.white else 'b'} {cast} {ep} {self.half} {self.full}"

    def _rep_key(self):
        return " ".join(self.fen().split()[:4])

    # ---- attacks --------------------------------------------------------
    @staticmethod
    def _attacked(board, sq, by_white):
        r, c = divmod(sq, 8)
        pawn = "P" if by_white else "p"
        pr = r + 1 if by_white else r - 1                       # a white pawn attacks from the row below (higher index)
        for dc in (-1, 1):
            if 0 <= pr < 8 and 0 <= c + dc < 8 and board[pr * 8 + c + dc] == pawn:
                return True
        kn = "N" if by_white else "n"
        for dr, dc in KNIGHT:
            rr, cc = r + dr, c + dc
            if 0 <= rr < 8 and 0 <= cc < 8 and board[rr * 8 + cc] == kn:
                return True
        kg = "K" if by_white else "k"
        for dr, dc in KING:
            rr, cc = r + dr, c + dc
            if 0 <= rr < 8 and 0 <= cc < 8 and board[rr * 8 + cc] == kg:
                return True
        for dirs, sliders in ((BISHOP, "BQ" if by_white else "bq"), (ROOK, "RQ" if by_white else "rq")):
            for dr, dc in dirs:
                rr, cc = r + dr, c + dc
                while 0 <= rr < 8 and 0 <= cc < 8:
                    p = board[rr * 8 + cc]
                    if p:
                        if p in sliders:
                            return True
                        break
                    rr += dr
                    cc += dc
        return False

    def in_check(self, white=None, board=None):
        white = self.white if white is None else white
        board = board or self.board
        k = board.index("K" if white else "k")
        return self._attacked(board, k, not white)

    # ---- move generation ------------------------------------------------
    def _pseudo(self):
        b, white = self.board, self.white
        out = []
        for i, p in enumerate(b):
            if not p or _is_white(p) != white:
                continue
            r, c = divmod(i, 8)
            t = p.lower()
            if t == "p":
                d = -1 if white else 1
                start = 6 if white else 1
                last = 0 if white else 7
                r1 = r + d
                if 0 <= r1 < 8 and not b[r1 * 8 + c]:
                    self._pawn_to(out, i, r1 * 8 + c, r1 == last)
                    if r == start and not b[(r + 2 * d) * 8 + c]:
                        out.append((i, (r + 2 * d) * 8 + c, ""))
                for dc in (-1, 1):
                    cc = c + dc
                    if 0 <= r1 < 8 and 0 <= cc < 8:
                        to = r1 * 8 + cc
                        if b[to] and _is_white(b[to]) != white:
                            self._pawn_to(out, i, to, r1 == last)
                        elif to == self.ep and not b[to]:
                            out.append((i, to, ""))
            elif t in "nk":
                for dr, dc in (KNIGHT if t == "n" else KING):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < 8 and 0 <= cc < 8:
                        q = b[rr * 8 + cc]
                        if not q or _is_white(q) != white:
                            out.append((i, rr * 8 + cc, ""))
                if t == "k":
                    self._castles(out, i)
            else:
                dirs = BISHOP if t == "b" else ROOK if t == "r" else BISHOP + ROOK
                for dr, dc in dirs:
                    rr, cc = r + dr, c + dc
                    while 0 <= rr < 8 and 0 <= cc < 8:
                        q = b[rr * 8 + cc]
                        if not q:
                            out.append((i, rr * 8 + cc, ""))
                        else:
                            if _is_white(q) != white:
                                out.append((i, rr * 8 + cc, ""))
                            break
                        rr += dr
                        cc += dc
        return out

    @staticmethod
    def _pawn_to(out, frm, to, promote):
        if promote:
            out.extend((frm, to, x) for x in "qrbn")
        else:
            out.append((frm, to, ""))

    def _castles(self, out, ksq):
        b, white = self.board, self.white
        home = 60 if white else 4
        if ksq != home or self.in_check():
            return
        rook = "R" if white else "r"
        if ("K" if white else "k") in self.castle and b[home + 3] == rook and not b[home + 1] and not b[home + 2] \
                and not self._attacked(b, home + 1, not white) and not self._attacked(b, home + 2, not white):
            out.append((home, home + 2, ""))
        if ("Q" if white else "q") in self.castle and b[home - 4] == rook and not b[home - 1] and not b[home - 2] and not b[home - 3] \
                and not self._attacked(b, home - 1, not white) and not self._attacked(b, home - 2, not white):
            out.append((home, home - 2, ""))

    def _apply(self, board, mv):
        """Board after a move (castling rook and en-passant victim included). Does not touch any other state."""
        frm, to, promo = mv
        nb = board[:]
        p = nb[frm]
        nb[to] = (promo.upper() if _is_white(p) else promo) if promo else p
        nb[frm] = ""
        if p.lower() == "p" and to == self.ep and not board[to] and frm % 8 != to % 8:
            nb[to + (8 if _is_white(p) else -8)] = ""
        if p.lower() == "k" and abs(to - frm) == 2:
            if to > frm:
                nb[frm + 1], nb[frm + 3] = nb[frm + 3], ""
            else:
                nb[frm - 1], nb[frm - 4] = nb[frm - 4], ""
        return nb

    def legal(self):
        white = self.white
        out = []
        for mv in self._pseudo():
            if not self.in_check(white, self._apply(self.board, mv)):
                out.append(mv)
        return out

    def legal_uci(self):
        return [sq_name(f) + sq_name(t) + pr for f, t, pr in self.legal()]

    # ---- making a move --------------------------------------------------
    def _san(self, mv, legal):
        frm, to, promo = mv
        p = self.board[frm]
        t = p.lower()
        capture = bool(self.board[to]) or (t == "p" and to == self.ep and frm % 8 != to % 8)
        if t == "k" and abs(to - frm) == 2:
            s = "O-O" if to > frm else "O-O-O"
        elif t == "p":
            s = (FILES[frm % 8] + "x" if capture else "") + sq_name(to) + (f"={promo.upper()}" if promo else "")
        else:
            others = [m for m in legal if m != mv and self.board[m[0]] == p and m[1] == to]
            dis = ""
            if others:
                if not any(m[0] % 8 == frm % 8 for m in others):
                    dis = FILES[frm % 8]
                elif not any(m[0] // 8 == frm // 8 for m in others):
                    dis = str(8 - frm // 8)
                else:
                    dis = sq_name(frm)
            s = t.upper() + dis + ("x" if capture else "") + sq_name(to)
        return s

    def push_uci(self, uci):
        if not isinstance(uci, str) or not UCI_RE.match(uci):
            raise GameError("illegal", "That is not a legal move.")
        mv = (sq_index(uci[:2]), sq_index(uci[2:4]), uci[4:])
        legal = self.legal()
        if mv not in legal:
            raise GameError("illegal", "That is not a legal move.")
        san = self._san(mv, legal)
        frm, to, promo = mv
        p = self.board[frm]
        t = p.lower()
        capture = bool(self.board[to]) or (t == "p" and to == self.ep and frm % 8 != to % 8)
        was_white = self.white
        nb = self._apply(self.board, mv)
        # castling rights
        for sq in (frm, to):
            for right, home in (("K", 63), ("Q", 56), ("k", 7), ("q", 0)):
                if sq == home:
                    self.castle.discard(right)
        if t == "k":
            self.castle -= set("KQ" if was_white else "kq")
        self.ep = (frm + to) // 2 if t == "p" and abs(to - frm) == 16 else None
        self.half = 0 if (t == "p" or capture) else self.half + 1
        if not was_white:
            self.full += 1
        self.board = nb
        self.white = not was_white
        self.last = (frm, to)
        check = self.in_check()
        self.reps[self._rep_key()] += 1
        self.over = None
        self._update_over()
        if self.over and self.over[0] == "checkmate":
            san += "#"
        elif check:
            san += "+"
        self.history.append(san)

    def _insufficient(self):
        pieces = [p for p in self.board if p and p.lower() != "k"]
        if not pieces:
            return True
        if all(p.lower() in "nb" for p in pieces) and len(pieces) == 1:
            return True
        if all(p.lower() == "b" for p in pieces):                       # bishops all on one colour
            squares = {(i // 8 + i % 8) % 2 for i, p in enumerate(self.board) if p and p.lower() == "b"}
            return len(squares) == 1
        return False

    def _update_over(self):
        if not self.legal():
            self.over = ("checkmate", 1 if self.white else 0) if self.in_check() else ("stalemate", None)
        elif self._insufficient():
            self.over = ("insufficient", None)
        elif self.reps[self._rep_key()] >= 3:
            self.over = ("repetition", None)
        elif self.half >= 150:
            self.over = ("fifty", None)

    # ---- the interface GameSession uses -----------------------------------
    def turn_seat(self):
        return 0 if self.white else 1

    def move(self, seat, mv):
        if seat != self.turn_seat():
            raise GameError("not_your_turn", "It is not your turn.")
        self.push_uci(mv if isinstance(mv, str) else "")

    def outcome(self):
        return self.over

    def public(self):
        return {"fen": self.fen(), "legal": [] if self.over else self.legal_uci(), "history": self.history[-400:],
                "last": [sq_name(self.last[0]), sq_name(self.last[1])] if self.last else None,
                "check": sq_name(self.board.index("K" if self.white else "k")) if self.in_check() else None}

    @classmethod
    def restore(cls, pub):
        fen = pub.get("fen") if isinstance(pub, dict) else None
        if not isinstance(fen, str) or len(fen) > 100:
            raise GameError("bad_state", "Invalid position.")
        g = cls(fen)
        hist = pub.get("history")
        if isinstance(hist, list):
            g.history = [str(x)[:12] for x in hist]
        last = pub.get("last")
        if isinstance(last, list) and len(last) == 2 and all(isinstance(x, str) and re.match(r"^[a-h][1-8]$", x) for x in last):
            g.last = (sq_index(last[0]), sq_index(last[1]))
        return g


# --------------------------------------------------------------------------- #
#  Grid games
# --------------------------------------------------------------------------- #
class ConnectFour:
    kind = "connect4"
    seats_labels = ("Red", "Yellow")
    COLS, ROWS = 7, 6

    def __init__(self, grid=None):
        self.grid = [list(r) for r in grid] if grid else [[""] * self.COLS for _ in range(self.ROWS)]     # row 0 is the top
        self.moves = sum(1 for r in self.grid for x in r if x)
        self.win_cells = []
        self.last = None
        self.over = None
        self._check_over()

    def turn_seat(self):
        return self.moves % 2

    def legal_cols(self):
        return [] if self.over else [c for c in range(self.COLS) if not self.grid[0][c]]

    def move(self, seat, col):
        if seat != self.turn_seat():
            raise GameError("not_your_turn", "It is not your turn.")
        if isinstance(col, bool) or not isinstance(col, int) or col not in self.legal_cols():
            raise GameError("illegal", "That column is full.")
        for r in range(self.ROWS - 1, -1, -1):
            if not self.grid[r][col]:
                self.grid[r][col] = "R" if seat == 0 else "Y"
                self.last = [r, col]
                break
        self.moves += 1
        self._check_over()

    def _check_over(self):
        g = self.grid
        for r in range(self.ROWS):
            for c in range(self.COLS):
                p = g[r][c]
                if not p:
                    continue
                for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                    cells = [(r + k * dr, c + k * dc) for k in range(4)]
                    if all(0 <= rr < self.ROWS and 0 <= cc < self.COLS and g[rr][cc] == p for rr, cc in cells):
                        self.win_cells = [list(x) for x in cells]
                        self.over = ("four", 0 if p == "R" else 1)
                        return
        if all(g[0][c] for c in range(self.COLS)):
            self.over = ("full", None)

    def outcome(self):
        return self.over

    def public(self):
        return {"grid": ["".join(x or "." for x in r) for r in self.grid], "legal": self.legal_cols(), "last": self.last, "win": self.win_cells}

    @classmethod
    def restore(cls, pub):
        rows = pub.get("grid") if isinstance(pub, dict) else None
        if not (isinstance(rows, list) and len(rows) == cls.ROWS and all(isinstance(r, str) and len(r) == cls.COLS and set(r) <= set("RY.") for r in rows)):
            raise GameError("bad_state", "Invalid board.")
        g = cls([[("" if x == "." else x) for x in r] for r in rows])
        last = pub.get("last")
        if isinstance(last, list) and len(last) == 2 and all(isinstance(x, int) for x in last):
            g.last = last
        return g


class TicTacToe:
    kind = "tictactoe"
    seats_labels = ("X", "O")
    LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))

    def __init__(self, cells=None):
        self.cells = list(cells) if cells else [""] * 9
        self.moves = sum(1 for x in self.cells if x)
        self.win_cells = []
        self.over = None
        self._check_over()

    def turn_seat(self):
        return self.moves % 2

    def move(self, seat, idx):
        if seat != self.turn_seat():
            raise GameError("not_your_turn", "It is not your turn.")
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < 9 or self.cells[idx] or self.over:
            raise GameError("illegal", "That square is taken.")
        self.cells[idx] = "X" if seat == 0 else "O"
        self.moves += 1
        self._check_over()

    def _check_over(self):
        for a, b, c in self.LINES:
            if self.cells[a] and self.cells[a] == self.cells[b] == self.cells[c]:
                self.win_cells = [a, b, c]
                self.over = ("three", 0 if self.cells[a] == "X" else 1)
                return
        if all(self.cells):
            self.over = ("full", None)

    def outcome(self):
        return self.over

    def public(self):
        return {"cells": [x or "." for x in self.cells], "legal": [] if self.over else [i for i, x in enumerate(self.cells) if not x], "win": self.win_cells}

    @classmethod
    def restore(cls, pub):
        cells = pub.get("cells") if isinstance(pub, dict) else None
        if not (isinstance(cells, list) and len(cells) == 9 and all(x in ("X", "O", ".") for x in cells)):
            raise GameError("bad_state", "Invalid board.")
        return cls([("" if x == "." else x) for x in cells])


class Reversi:
    kind = "reversi"
    seats_labels = ("Black", "White")
    DIRS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]

    def __init__(self, cells=None, turn=0):
        if cells:
            self.cells = list(cells)
        else:
            self.cells = [""] * 64
            self.cells[27] = self.cells[36] = "W"
            self.cells[28] = self.cells[35] = "B"
        self.turn = turn
        self.last = None
        self.over = None
        self.passed = None                  # seat that had to pass last
        self._settle()

    @staticmethod
    def _me(seat):
        return "B" if seat == 0 else "W"

    def flips(self, seat, idx):
        if self.cells[idx]:
            return []
        me, you = self._me(seat), self._me(1 - seat)
        r, c = divmod(idx, 8)
        out = []
        for dr, dc in self.DIRS:
            rr, cc, run = r + dr, c + dc, []
            while 0 <= rr < 8 and 0 <= cc < 8 and self.cells[rr * 8 + cc] == you:
                run.append(rr * 8 + cc)
                rr += dr
                cc += dc
            if run and 0 <= rr < 8 and 0 <= cc < 8 and self.cells[rr * 8 + cc] == me:
                out.extend(run)
        return out

    def legal_for(self, seat):
        return [i for i in range(64) if not self.cells[i] and self.flips(seat, i)]

    def turn_seat(self):
        return self.turn

    def move(self, seat, idx):
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < 64:
            raise GameError("illegal", "That is not a legal move.")
        fl = self.flips(seat, idx)
        if not fl or self.over:
            raise GameError("illegal", "That is not a legal move.")
        self.cells[idx] = self._me(seat)
        for i in fl:
            self.cells[i] = self._me(seat)
        self.last = idx
        self.turn = 1 - seat
        self.passed = None
        self._settle()

    def _settle(self):
        """If the player to move has no move they pass; if neither has one the game is over."""
        if self.legal_for(self.turn):
            return
        if self.legal_for(1 - self.turn):
            self.passed = self.turn
            self.turn = 1 - self.turn
            return
        b, w = self.cells.count("B"), self.cells.count("W")
        self.over = ("count", 0 if b > w else 1 if w > b else None)

    def outcome(self):
        return self.over

    def public(self):
        return {"cells": [x or "." for x in self.cells], "legal": [] if self.over else self.legal_for(self.turn), "turn": self.turn, "last": self.last,
                "passed": self.passed, "score": [self.cells.count("B"), self.cells.count("W")]}

    @classmethod
    def restore(cls, pub):
        cells = pub.get("cells") if isinstance(pub, dict) else None
        turn = pub.get("turn") if isinstance(pub, dict) else None
        if not (isinstance(cells, list) and len(cells) == 64 and all(x in ("B", "W", ".") for x in cells) and turn in (0, 1)):
            raise GameError("bad_state", "Invalid board.")
        return cls([("" if x == "." else x) for x in cells], turn)



# --------------------------------------------------------------------------- #
#  Checkers (English draughts): forced captures, multi-jumps, kings
# --------------------------------------------------------------------------- #
class Checkers:
    """8x8, dark squares only. Seat 0 (light) starts at the bottom and moves up; seat 1 (dark) moves down.
    Captures are compulsory. A multi-jump is played one hop at a time: the piece that just jumped must keep jumping."""
    kind = "checkers"
    seats_labels = ("Light", "Dark")

    def __init__(self, board=None, turn=0, chain=None, quiet=0):
        if board:
            self.b = list(board)
        else:
            self.b = ["."] * 64
            for r in range(8):
                for c in range(8):
                    if (r + c) % 2 == 1:
                        if r < 3:
                            self.b[r * 8 + c] = "b"
                        elif r > 4:
                            self.b[r * 8 + c] = "w"
        self.turn = turn
        self.chain = chain
        self.quiet = quiet                     # moves since the last capture or man move (draw at 80 half-moves)
        self.over = None
        self._settle()

    @staticmethod
    def _mine(piece, seat):
        return piece.lower() == ("w" if seat == 0 else "b") and piece != "."

    def _dirs(self, piece):
        if piece.isupper():
            return ((-1, -1), (-1, 1), (1, -1), (1, 1))
        return ((-1, -1), (-1, 1)) if piece == "w" else ((1, -1), (1, 1))

    def _jumps(self, sq):
        p = self.b[sq]
        r, c = divmod(sq, 8)
        out = []
        for dr, dc in self._dirs(p):
            r1, c1, r2, c2 = r + dr, c + dc, r + 2 * dr, c + 2 * dc
            if 0 <= r2 < 8 and 0 <= c2 < 8:
                mid = self.b[r1 * 8 + c1]
                if mid != "." and mid.lower() != p.lower() and self.b[r2 * 8 + c2] == ".":
                    out.append((sq, r2 * 8 + c2, r1 * 8 + c1))
        return out

    def _steps(self, sq):
        p = self.b[sq]
        r, c = divmod(sq, 8)
        out = []
        for dr, dc in self._dirs(p):
            r1, c1 = r + dr, c + dc
            if 0 <= r1 < 8 and 0 <= c1 < 8 and self.b[r1 * 8 + c1] == ".":
                out.append((sq, r1 * 8 + c1, None))
        return out

    def legal_full(self, seat=None):
        seat = self.turn if seat is None else seat
        squares = [self.chain] if self.chain is not None else [i for i, p in enumerate(self.b) if self._mine(p, seat)]
        jumps = [m for i in squares for m in self._jumps(i)]
        if jumps or self.chain is not None:
            return jumps
        return [m for i in squares for m in self._steps(i)]

    def legal(self):
        return [[a, b] for a, b, _ in self.legal_full()]

    def turn_seat(self):
        return self.turn

    def move(self, seat, mv):
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        if self.over:
            raise GameError("over", "The game is over.")
        try:
            a, b = int(mv["from"]), int(mv["to"])
        except (TypeError, KeyError, ValueError):
            raise GameError("illegal", "That is not a move.")
        found = next((m for m in self.legal_full() if m[0] == a and m[1] == b), None)
        if found is None:
            raise GameError("illegal", "That move is not allowed. Captures are compulsory.")
        piece = self.b[a]
        self.b[a] = "."
        self.b[b] = piece
        if found[2] is not None:
            self.b[found[2]] = "."
        row = b // 8
        crowned = not piece.isupper() and ((piece == "w" and row == 0) or (piece == "b" and row == 7))
        if crowned:
            self.b[b] = piece.upper()
        self.quiet = 0 if (found[2] is not None or not piece.isupper()) else self.quiet + 1
        if found[2] is not None and not crowned and self._jumps(b):
            self.chain = b                       # same player jumps again with the same piece
        else:
            self.chain = None
            self.turn = 1 - self.turn
        self._settle()

    def _settle(self):
        if not self.legal_full():
            self.over = ("no_moves", 1 - self.turn)
        elif self.quiet >= 80:
            self.over = ("fifty", None)

    def outcome(self):
        return self.over

    def public(self):
        return {"board": "".join(self.b), "legal": [] if self.over else self.legal(), "chain": self.chain, "turn": self.turn}

    @classmethod
    def restore(cls, pub):
        s = pub.get("board") if isinstance(pub, dict) else None
        if not (isinstance(s, str) and len(s) == 64 and set(s) <= set(".wWbB")):
            raise GameError("bad_state", "Invalid board.")
        turn = pub.get("turn")
        chain = pub.get("chain")
        return cls(list(s), turn if turn in (0, 1) else 0, chain if isinstance(chain, int) and 0 <= chain < 64 else None)


# --------------------------------------------------------------------------- #
#  Dots and Boxes
# --------------------------------------------------------------------------- #
class DotsBoxes:
    """5 x 5 boxes. A move draws one line; closing a box scores it and gives another turn. Most boxes wins."""
    kind = "dots"
    seats_labels = ("Blue", "Red")
    R = C = 5

    def __init__(self, h=None, v=None, owner=None, turn=0):
        self.h = [list(r) for r in h] if h else [[0] * self.C for _ in range(self.R + 1)]
        self.v = [list(r) for r in v] if v else [[0] * (self.C + 1) for _ in range(self.R)]
        self.owner = list(owner) if owner else [-1] * (self.R * self.C)
        self.turn = turn
        self.last = None
        self.over = None
        self._settle()

    def turn_seat(self):
        return self.turn

    def _box_done(self, r, c):
        return self.h[r][c] and self.h[r + 1][c] and self.v[r][c] and self.v[r][c + 1]

    def move(self, seat, mv):
        if seat != self.turn:
            raise GameError("not_your_turn", "It is not your turn.")
        if self.over:
            raise GameError("over", "The game is over.")
        try:
            t, r, c = mv["t"], int(mv["r"]), int(mv["c"])
        except (TypeError, KeyError, ValueError):
            raise GameError("illegal", "That is not a line.")
        if t == "h" and 0 <= r <= self.R and 0 <= c < self.C:
            lines = self.h
        elif t == "v" and 0 <= r < self.R and 0 <= c <= self.C:
            lines = self.v
        else:
            raise GameError("illegal", "That is not a line.")
        if lines[r][c]:
            raise GameError("illegal", "That line is already drawn.")
        lines[r][c] = 1
        self.last = [t, r, c]
        closed = 0
        cand = [(r - 1, c), (r, c)] if t == "h" else [(r, c - 1), (r, c)]
        for br, bc in cand:
            if 0 <= br < self.R and 0 <= bc < self.C and self.owner[br * self.C + bc] < 0 and self._box_done(br, bc):
                self.owner[br * self.C + bc] = seat
                closed += 1
        if not closed:
            self.turn = 1 - self.turn
        self._settle()

    def _settle(self):
        if all(o >= 0 for o in self.owner):
            a, b = self.owner.count(0), self.owner.count(1)
            self.over = ("full", 0 if a > b else 1 if b > a else None)

    def outcome(self):
        return self.over

    def public(self):
        return {"h": self.h, "v": self.v, "owner": self.owner, "turn": self.turn, "last": self.last,
                "score": [self.owner.count(0), self.owner.count(1)], "rows": self.R, "cols": self.C}

    @classmethod
    def restore(cls, pub):
        try:
            h, v, o = pub["h"], pub["v"], pub["owner"]
            ok = (len(h) == cls.R + 1 and all(len(x) == cls.C for x in h) and len(v) == cls.R and all(len(x) == cls.C + 1 for x in v)
                  and len(o) == cls.R * cls.C and all(x in (0, 1) for r in h + v for x in r) and all(x in (-1, 0, 1) for x in o))
        except (TypeError, KeyError):
            ok = False
        if not ok:
            raise GameError("bad_state", "Invalid board.")
        return cls(h, v, o, pub.get("turn") if pub.get("turn") in (0, 1) else 0)


ENGINES = {"chess": Chess, "connect4": ConnectFour, "tictactoe": TicTacToe, "reversi": Reversi, "checkers": Checkers, "dots": DotsBoxes}


# --------------------------------------------------------------------------- #
#  A game in a room: seats, resign, draw offers, rematch
# --------------------------------------------------------------------------- #
class GameSession:
    def __init__(self, kind, engine=None):
        if kind not in ENGINES:
            raise GameError("bad_game", "Unknown game.")
        self.kind = kind
        self.engine = engine or ENGINES[kind]()
        self.seats = [None, None]            # member ids
        self.draw_offer = None               # seat that offered a draw
        self.ended = None                    # None | ("resigned"|"agreed"|<engine reason>, winner_seat|None)
        self.moves = 0
        self.rev = 0
        self.id = secrets.token_hex(4)
        self.wins = [0, 0]                   # series score by seat (kept across rematches by rooms.py)

    # -- seats
    def seat_of(self, mid):
        return self.seats.index(mid) if mid in self.seats else None

    def sit(self, mid, seat=None):
        if self.seat_of(mid) is not None:
            raise GameError("already_seated", "You are already playing.")
        if seat not in (0, 1):
            seat = 0 if self.seats[0] is None else 1 if self.seats[1] is None else None
        if seat is None or self.seats[seat] is not None:
            raise GameError("seat_taken", "Both seats are taken.")
        self.seats[seat] = mid
        self.rev += 1
        return seat

    def stand(self, mid):
        s = self.seat_of(mid)
        if s is None:
            return
        self.seats[s] = None
        if self.draw_offer is not None:
            self.draw_offer = None
        self.rev += 1

    # -- state
    def status(self):
        if self.ended or self.engine.outcome():
            return "over"
        return "playing" if all(self.seats) else "waiting"

    def result(self):
        out = self.ended or self.engine.outcome()
        if not out:
            return None
        return {"reason": out[0], "winner": out[1]}

    def move(self, mid, mv):
        seat = self.seat_of(mid)
        if seat is None:
            raise GameError("not_seated", "Take a seat to play.")
        if self.status() == "over":
            raise GameError("over", "This game is over.")
        if not all(self.seats):
            raise GameError("waiting", "Waiting for an opponent.")
        self.engine.move(seat, mv)
        self.moves += 1
        self.draw_offer = None
        self.rev += 1
        if self.engine.outcome():
            self._tally()

    def resign(self, mid):
        seat = self.seat_of(mid)
        if seat is None or self.status() != "playing":
            raise GameError("illegal", "Nothing to resign.")
        self.ended = ("resigned", 1 - seat)
        self.rev += 1
        self._tally()

    def offer_draw(self, mid):
        seat = self.seat_of(mid)
        if seat is None or self.status() != "playing":
            raise GameError("illegal", "You cannot offer a draw now.")
        self.draw_offer = seat
        self.rev += 1

    def answer_draw(self, mid, accept):
        seat = self.seat_of(mid)
        if seat is None or self.draw_offer is None or self.draw_offer == seat:
            raise GameError("illegal", "There is no draw offer for you.")
        if accept:
            self.ended = ("agreed", None)
            self._tally()
        self.draw_offer = None
        self.rev += 1

    def _tally(self):
        out = self.result()
        if out and out["winner"] in (0, 1):
            self.wins[out["winner"]] += 1

    def public(self, names=None):
        names = names or {}
        return {"id": self.id, "kind": self.kind, "title": TITLES[self.kind], "labels": list(self.engine.seats_labels),
                "seats": list(self.seats), "names": [names.get(m) for m in self.seats], "status": self.status(), "turn": self.engine.turn_seat(),
                "result": self.result(), "drawOffer": self.draw_offer, "moves": self.moves, "rev": self.rev, "wins": list(self.wins),
                "state": self.engine.public()}

    def rematch(self):
        """A fresh game of the same kind with the seats swapped; the series score stays."""
        g = GameSession(self.kind)
        g.seats = [self.seats[1], self.seats[0]]
        g.wins = [self.wins[1], self.wins[0]]
        return g

    @classmethod
    def restore(cls, pub, members):
        """Rebuild a game from what a client still has after the server restarted. Seats only for people in the room."""
        if not isinstance(pub, dict) or pub.get("kind") not in ENGINES:
            raise GameError("bad_state", "Invalid game.")
        engine = ENGINES[pub["kind"]].restore(pub.get("state"))
        g = cls(pub["kind"], engine)
        seats = pub.get("seats")
        if isinstance(seats, list) and len(seats) == 2:
            g.seats = [s if isinstance(s, str) and (s in members or bots_mod.is_bot(s)) else None for s in seats]
        if isinstance(pub.get("id"), str) and re.match(r"^[0-9a-f]{8}$", pub["id"]):
            g.id = pub["id"]
        wins = pub.get("wins")
        if isinstance(wins, list) and len(wins) == 2 and all(isinstance(x, int) and 0 <= x < 10 ** 4 for x in wins):
            g.wins = wins
        res = pub.get("result")
        if isinstance(res, dict) and res.get("reason") in ("resigned", "agreed") and not engine.outcome():
            w = res.get("winner")
            g.ended = (res["reason"], w if w in (0, 1) else None)
        mv = pub.get("moves")
        g.moves = mv if isinstance(mv, int) and 0 <= mv < 10 ** 5 else 0
        return g


# --------------------------------------------------------------------------- #
#  One entry point for rooms.py: two-seat games live here, bigger tables in party.py
# --------------------------------------------------------------------------- #
def new_session(kind, picker=None):
    if kind in SOCIAL_KINDS:
        import social
        return social.new(kind, picker)
    if kind in PARTY_KINDS:
        import party
        return party.PartySession(kind)
    return GameSession(kind)


def restore_session(pub, members):
    kind = pub.get("kind") if isinstance(pub, dict) else None
    if kind in SOCIAL_KINDS:                       # no browser knows the hidden half of these, so they cannot be brought back
        raise GameError("bad_state", "This game cannot be restored.")
    if kind in PARTY_KINDS:
        import party
        return party.PartySession.restore(pub, members)
    return GameSession.restore(pub, members)
