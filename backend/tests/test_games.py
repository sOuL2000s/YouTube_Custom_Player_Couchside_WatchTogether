"""Chess rules (perft against known node counts), the other games, and the seating / resign / draw logic."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import games  # noqa: E402
from games import Chess, ConnectFour, GameError, GameSession, Reversi, TicTacToe  # noqa: E402


def perft(game, depth):
    if depth == 0:
        return 1
    n = 0
    for mv in game.legal():
        saved = (game.board[:], game.white, set(game.castle), game.ep, game.half, game.full)
        nb = game._apply(game.board, mv)
        piece = game.board[mv[0]]
        game.board = nb
        # minimal state update (what perft needs): side, castling rights, en-passant square
        was_white = game.white
        game.white = not was_white
        old_ep, old_castle = game.ep, set(game.castle)
        for sq in (mv[0], mv[1]):
            for right, home in (("K", 63), ("Q", 56), ("k", 7), ("q", 0)):
                if sq == home:
                    game.castle.discard(right)
        if piece.lower() == "k":
            game.castle -= set("KQ" if was_white else "kq")
        game.ep = (mv[0] + mv[1]) // 2 if piece.lower() == "p" and abs(mv[1] - mv[0]) == 16 else None
        n += perft(game, depth - 1)
        game.board, game.white, game.castle, game.ep, game.half, game.full = saved
        game.ep, game.castle = old_ep, old_castle
    return n


class ChessTests(unittest.TestCase):
    def test_perft_start_position(self):
        g = Chess()
        self.assertEqual([perft(g, d) for d in (1, 2, 3)], [20, 400, 8902])

    def test_perft_kiwipete(self):             # castling, pins, en passant, promotions all at once
        g = Chess("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1")
        self.assertEqual([perft(g, d) for d in (1, 2)], [48, 2039])

    def test_perft_position_3_and_5(self):
        self.assertEqual([perft(Chess("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"), d) for d in (1, 2, 3, 4)], [14, 191, 2812, 43238])
        self.assertEqual([perft(Chess("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8"), d) for d in (1, 2)], [44, 1486])

    def test_scholars_mate(self):
        g = Chess()
        for m in ("e2e4", "e7e5", "d1h5", "b8c6", "f1c4", "g8f6", "h5f7"):
            g.push_uci(m)
        self.assertEqual(g.over, ("checkmate", 0))
        self.assertEqual(g.history[-1], "Qxf7#")
        self.assertEqual(g.history[:3], ["e4", "e5", "Qh5"])
        self.assertEqual(g.public()["legal"], [])

    def test_illegal_moves_are_refused(self):
        g = Chess()
        for bad in ("e2e5", "e7e5", "a1a3", "zzzz", "e2e4q", "", None, 5):
            with self.assertRaises(GameError, msg=str(bad)):
                g.push_uci(bad)
        g.push_uci("e2e4")
        self.assertEqual(g.fen().split()[1], "b")

    def test_castling_en_passant_and_promotion(self):
        g = Chess("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        g.push_uci("e1g1")
        self.assertEqual((g.board[62], g.board[61]), ("K", "R"))   # king on g1, rook jumped to f1
        self.assertEqual(g.history[-1], "O-O")
        self.assertNotIn("K", g.castle)
        g.push_uci("e8c8")
        self.assertEqual(g.history[-1], "O-O-O")
        ep = Chess("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1")
        ep.push_uci("e5d6")
        self.assertEqual(ep.board[sq := games.sq_index("d5")], "")      # the captured pawn is gone
        self.assertEqual(ep.history[-1], "exd6")
        pr = Chess("8/P6k/8/8/8/8/8/K7 w - - 0 1")
        self.assertIn("a7a8q", pr.legal_uci())
        self.assertEqual(len([m for m in pr.legal_uci() if m.startswith("a7a8")]), 4)
        pr.push_uci("a7a8n")
        self.assertEqual(pr.board[0], "N")
        self.assertEqual(pr.history[-1], "a8=N")

    def test_cannot_castle_through_or_out_of_check(self):
        g = Chess("4k3/8/8/8/8/5r2/8/R3K2R w KQ - 0 1")        # f1 attacked
        self.assertNotIn("e1g1", g.legal_uci())
        self.assertIn("e1c1", g.legal_uci())
        g2 = Chess("4k3/8/8/8/8/4r3/8/R3K2R w KQ - 0 1")       # in check
        self.assertNotIn("e1g1", g2.legal_uci())
        self.assertNotIn("e1c1", g2.legal_uci())

    def test_stalemate_and_insufficient_material(self):
        self.assertEqual(Chess("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1").over, ("stalemate", None))
        self.assertEqual(Chess("8/8/8/4k3/8/8/3KB3/8 w - - 0 1").over, ("insufficient", None))
        self.assertIsNone(Chess("8/8/8/4k3/8/8/3KR3/8 w - - 0 1").over)

    def test_threefold_repetition(self):
        g = Chess()
        for m in ("g1f3", "g8f6", "f3g1", "f6g8") * 2:
            g.push_uci(m)
        self.assertEqual(g.over, ("repetition", None))

    def test_san_disambiguation(self):
        g = Chess("4k3/8/8/8/8/8/4K3/R6R w - - 0 1")
        g.push_uci("a1d1")
        self.assertEqual(g.history[-1], "Rad1")                  # both rooks could reach d1
        g2 = Chess("4k3/8/8/8/8/8/4K3/R6R w - - 0 1")
        g2.push_uci("h1f1")
        self.assertEqual(g2.history[-1], "Rhf1")
        g3 = Chess("4k3/8/8/8/8/8/4K3/R6R w - - 0 1")
        g3.push_uci("a1a8")
        self.assertEqual(g3.history[-1], "Ra8+")

    def test_restore_round_trip(self):
        g = Chess()
        for m in ("e2e4", "c7c5", "g1f3"):
            g.push_uci(m)
        r = Chess.restore(g.public())
        self.assertEqual(r.fen(), g.fen())
        self.assertEqual(r.history, g.history)
        self.assertEqual(r.last, g.last)
        with self.assertRaises(GameError):
            Chess.restore({"fen": "garbage"})
        with self.assertRaises(GameError):
            Chess.restore({"fen": "8/8/8/8/8/8/8/8 w - - 0 1"})   # no kings


class OtherGameTests(unittest.TestCase):
    def test_connect_four_vertical_win(self):
        g = ConnectFour()
        for _ in range(3):
            g.move(0, 0)
            g.move(1, 1)
        g.move(0, 0)
        self.assertEqual(g.outcome(), ("four", 0))
        self.assertEqual(len(g.win_cells), 4)
        self.assertEqual(g.public()["legal"], [])

    def test_connect_four_diagonal_and_full_column(self):
        g = ConnectFour()
        seq = [(0, 0), (1, 1), (0, 1), (1, 2), (0, 2), (1, 3), (0, 2), (1, 3), (0, 3), (1, 6), (0, 3)]
        for seat, col in seq:
            g.move(seat, col)
        self.assertIsNotNone(g.outcome())
        col = ConnectFour()
        for i in range(6):
            col.move(i % 2, 0)
        with self.assertRaises(GameError):
            col.move(0, 0)

    def test_connect_four_input_validation(self):
        g = ConnectFour()
        for bad in (-1, 7, "3", None, True, 3.0):
            with self.assertRaises(GameError, msg=str(bad)):
                g.move(0, bad)
        with self.assertRaises(GameError):
            g.move(1, 3)                                         # not your turn

    def test_tictactoe(self):
        g = TicTacToe()
        for seat, i in ((0, 0), (1, 3), (0, 1), (1, 4), (0, 2)):
            g.move(seat, i)
        self.assertEqual(g.outcome(), ("three", 0))
        self.assertEqual(g.win_cells, [0, 1, 2])
        d = TicTacToe()
        for seat, i in ((0, 0), (1, 1), (0, 2), (1, 4), (0, 3), (1, 5), (0, 7), (1, 6), (0, 8)):
            d.move(seat, i)
        self.assertEqual(d.outcome(), ("full", None))
        with self.assertRaises(GameError):
            TicTacToe().move(0, 9)

    def test_reversi_opening_and_flips(self):
        g = Reversi()
        self.assertEqual(sorted(g.public()["legal"]), [19, 26, 37, 44])
        g.move(0, 19)
        self.assertEqual(g.public()["score"], [4, 1])
        self.assertEqual(g.turn, 1)
        with self.assertRaises(GameError):
            g.move(1, 0)

    def test_reversi_pass_and_end(self):
        g = Reversi(["B"] * 63 + [""], 0)
        self.assertEqual(g.outcome(), ("count", 0))              # nobody can move: counted
        lone = ["B", "B", "W"] + [""] * 61                        # White to move cannot, Black can: White passes
        p = Reversi(lone, 1)
        self.assertEqual((p.turn, p.passed), (0, 1))
        g2 = Reversi(["B"] * 8 + ["W"] * 56, 0)
        self.assertEqual(g2.outcome(), ("count", 1))

    def test_restore_validation(self):
        for cls in (ConnectFour, TicTacToe, Reversi):
            with self.assertRaises(GameError):
                cls.restore({"cells": ["Z"] * 64, "grid": ["x"] * 6, "turn": 0})
        g = TicTacToe()
        g.move(0, 4)
        self.assertEqual(TicTacToe.restore(g.public()).cells, g.cells)


class SessionTests(unittest.TestCase):
    def test_seats_turns_and_resign(self):
        s = GameSession("tictactoe")
        self.assertEqual(s.status(), "waiting")
        s.sit("a")
        s.sit("b")
        self.assertEqual(s.status(), "playing")
        with self.assertRaises(GameError):
            s.sit("c")
        with self.assertRaises(GameError):
            s.sit("a")
        with self.assertRaises(GameError):
            s.move("c", 0)                                       # spectator
        with self.assertRaises(GameError):
            s.move("b", 0)                                       # not b's turn
        s.move("a", 0)
        s.resign("a")
        self.assertEqual(s.result(), {"reason": "resigned", "winner": 1})
        self.assertEqual(s.wins, [0, 1])
        with self.assertRaises(GameError):
            s.move("b", 1)

    def test_need_two_players(self):
        s = GameSession("chess")
        s.sit("a")
        with self.assertRaises(GameError):
            s.move("a", "e2e4")

    def test_draw_offer_flow(self):
        s = GameSession("chess")
        s.sit("a", 0)
        s.sit("b", 1)
        s.offer_draw("a")
        with self.assertRaises(GameError):
            s.answer_draw("a", True)                             # cannot accept your own offer
        s.move("a", "e2e4")
        self.assertIsNone(s.draw_offer)                          # moving withdraws it
        s.offer_draw("b")
        s.answer_draw("a", True)
        self.assertEqual(s.result(), {"reason": "agreed", "winner": None})

    def test_rematch_swaps_colours_and_keeps_the_score(self):
        s = GameSession("chess")
        s.sit("a", 0)
        s.sit("b", 1)
        for m in ("f2f3", "e7e5", "g2g4", "d8h4"):
            s.move("a" if s.engine.turn_seat() == 0 else "b", m)
        self.assertEqual(s.result()["winner"], 1)
        r = s.rematch()
        self.assertEqual(r.seats, ["b", "a"])
        self.assertEqual(r.wins, [1, 0])
        self.assertEqual(r.status(), "playing")

    def test_restore_after_restart(self):
        s = GameSession("connect4")
        s.sit("a", 0)
        s.sit("b", 1)
        s.move("a", 3)
        pub = s.public()
        r = GameSession.restore(pub, members={"a", "b"})
        self.assertEqual(r.seats, ["a", "b"])
        self.assertEqual(r.engine.grid, s.engine.grid)
        r2 = GameSession.restore(pub, members={"a"})
        self.assertEqual(r2.seats, ["a", None])                  # people who are gone lose their seat
        with self.assertRaises(GameError):
            GameSession.restore({"kind": "poker"}, set())
        with self.assertRaises(GameError):
            GameSession.restore("x", set())


class RoomGameTests(unittest.TestCase):
    """The game as the room sees it: events, broadcasts, snapshots, walking out, and coming back after a server restart."""

    def setUp(self):
        import rooms
        self.rooms = rooms
        self.mgr = rooms.RoomManager(start_janitor=False)
        a = self.mgr.create({"token": "tok-a-" + "x" * 16, "name": "Ann"})
        self.code, self.a = a["code"], a["you"]
        b = self.mgr.join({"code": self.code, "token": "tok-b-" + "x" * 16, "name": "Bo"})
        self.b = b["you"]
        c = self.mgr.join({"code": self.code, "token": "tok-c-" + "x" * 16, "name": "Cy"})
        self.c = c["you"]
        self.room = self.mgr.get(self.code)
        self.m = {x: self.room.members[x] for x in (self.a, self.b, self.c)}

    def ev(self, who, **kw):
        return self.room.handle(who, {"type": "game", **kw})

    def test_full_game_and_spectator_rules(self):
        r = self.ev(self.a, op="start", kind="tictactoe")
        self.assertTrue(r["ok"])
        self.assertEqual(r["game"]["status"], "waiting")
        self.assertTrue(self.ev(self.b, op="sit")["ok"])
        self.assertFalse(self.ev(self.c, op="sit")["ok"])                       # both seats are taken
        self.assertEqual(self.ev(self.c, op="move", move=4)["error"], "not_seated")
        self.assertEqual(self.ev(self.b, op="move", move=4)["error"], "not_your_turn")
        for who, mv in ((self.a, 0), (self.b, 3), (self.a, 1), (self.b, 4), (self.a, 2)):
            self.assertTrue(self.ev(who, op="move", move=mv)["ok"])
        self.assertEqual(self.room.game_public()["result"], {"reason": "three", "winner": 0})
        self.assertEqual(self.room.snapshot(self.c)["game"]["state"]["win"], [0, 1, 2])   # a late joiner gets the position
        self.assertTrue(self.ev(self.a, op="rematch")["ok"])
        self.assertEqual(self.room.game.seats, [self.b, self.a])

    def test_bad_input_never_raises_or_changes_state(self):
        self.assertEqual(self.ev(self.a, op="move", move=0)["error"], "no_game")
        self.assertEqual(self.ev(self.a, op="start", kind="poker")["error"], "bad_game")
        self.assertEqual(self.ev(self.a, op="start", kind=["chess"])["error"], "bad_game")
        self.ev(self.a, op="start", kind="chess")
        self.ev(self.b, op="sit", seat=1)
        for bad in ("e2e5", {"x": 1}, 5, None, "e2e4;drop", "E2E4"):
            self.assertEqual(self.ev(self.a, op="move", move=bad)["error"], "illegal")
        self.assertEqual(self.room.game.moves, 0)
        with self.assertRaises(self.rooms.RoomError):
            self.ev(self.a, op="nonsense")

    def test_cannot_hijack_a_running_game_but_can_start_after_it(self):
        self.ev(self.a, op="start", kind="chess")
        self.ev(self.b, op="sit")
        self.assertEqual(self.ev(self.c, op="start", kind="connect4")["error"], "busy")
        self.assertEqual(self.ev(self.a, op="close")["error"], "illegal")
        self.ev(self.a, op="resign")
        self.assertTrue(self.ev(self.c, op="start", kind="connect4")["ok"])

    def test_leaving_a_running_game_resigns_and_frees_the_seat(self):
        self.ev(self.a, op="start", kind="chess")
        self.ev(self.b, op="sit")
        self.room.remove_member(self.b, "left")
        res = self.room.game_public()
        self.assertEqual(res["result"], {"reason": "resigned", "winner": 0})
        self.assertEqual(res["seats"][1], None)
        self.room.remove_member(self.a, "left")
        self.assertIsNone(self.room.game_public() if self.room.game else None)  # nobody left at the board

    def test_game_is_rebuilt_after_a_server_restart(self):
        self.ev(self.a, op="start", kind="chess")
        self.ev(self.b, op="sit")
        self.ev(self.a, op="move", move="e2e4")
        shown = self.room.game_public()
        mgr2 = self.rooms.RoomManager(start_janitor=False)
        snap = mgr2.join({"code": self.code, "token": "tok-a-" + "x" * 16, "name": "Ann", "rejoin": {"state": None, "queue": [], "game": shown}})
        g = snap["game"]
        self.assertEqual(g["state"]["fen"], shown["state"]["fen"])
        self.assertEqual(g["seats"][0], snap["you"])                              # Ann still has her seat
        self.assertIsNone(g["seats"][1])                                          # Bo is not back yet
        mgr3 = self.rooms.RoomManager(start_janitor=False)                        # rubbish from a client is ignored, not fatal
        for junk in ({"kind": "chess", "state": {"fen": "nope"}}, "x", {"kind": "chess", "state": None}, 5):
            code = self.rooms.RoomManager.__dict__ and self.code
            s2 = mgr3.join({"code": code, "token": "tok-q-" + "x" * 16, "name": "Q", "rejoin": {"state": None, "queue": [], "game": junk}}) if code not in mgr3._rooms else None
            mgr3._rooms.pop(code, None)
            self.assertTrue(s2 is None or s2["game"] is None)


if __name__ == "__main__":
    unittest.main()
