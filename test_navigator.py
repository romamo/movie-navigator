import json
import tempfile
import unittest
from pathlib import Path

import navigator


def doc(**over) -> dict:
    d = {
        "id": 326, "name": "Побег из Шоушенка", "alternativeName": "The Shawshank Redemption", "year": 1994,
        "rating": {"kp": 9.11, "imdb": 9.3}, "votes": {"kp": 1000000, "imdb": 3000000},
        "genres": [{"name": "драма"}], "countries": [{"name": "США"}], "movieLength": 142, "type": "movie",
        "description": "Бухгалтер Энди попадает в тюрьму", "slogan": "Страх сделает тебя пленником",
        "ageRating": 16, "poster": {"previewUrl": "https://example.test/326.jpg"},
        "persons": [
            {"name": "Фрэнк Дарабонт", "enProfession": "director"},
            {"name": None, "enName": "Tim Robbins", "enProfession": "actor"},
            {"name": None, "enName": None, "enProfession": "actor"},
        ],
        "videos": {"trailers": [{"url": "https://www.youtube.com/embed/PLl99DlL6b4", "site": "youtube"}]},
    }
    return d | over


class CompactTest(unittest.TestCase):
    def test_keeps_board_and_card_fields(self) -> None:
        f = navigator.compact(doc())
        self.assertEqual((f["id"], f["y"], f["g"], f["c"]), (326, 1994, ["драма"], ["США"]))
        self.assertEqual(f["dir"], ["Фрэнк Дарабонт"])
        self.assertEqual(f["act"], ["Tim Robbins"])
        self.assertEqual(f["tr"], "PLl99DlL6b4")
        self.assertEqual(f["p"], "https://example.test/326.jpg")

    def test_no_trailer(self) -> None:
        self.assertEqual(navigator.compact(doc(videos=None))["tr"], "")

    def test_rejects_bad_id(self) -> None:
        with self.assertRaises(ValueError):
            navigator.compact(doc(id=0))


class BuildTest(unittest.TestCase):
    def test_splits_board_and_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data, out = Path(tmp, "data"), Path(tmp, "out")
            data.mkdir()
            films = [
                navigator.compact(doc()),
                navigator.compact(doc(id=2, genres=[{"name": "аниме"}])),
                navigator.compact(doc(id=3, countries=[{"name": "Казахстан"}])),
                navigator.compact(doc(id=4, countries=[{"name": "Казахстан"}, {"name": "США"}])),
            ]
            (data / "films.jsonl").write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in films), encoding="utf-8")
            (data / "watched.txt").write_text("326:9,4", encoding="utf-8")
            navigator.build(data, out)
            board = json.loads((out / "data.json").read_text(encoding="utf-8"))
            self.assertEqual([f["id"] for f in board], [326, 4])
            self.assertEqual((board[0]["w"], board[0]["my"]), (1, 9))
            self.assertNotIn("my", board[1])
            self.assertNotIn("d", board[0])
            card = json.loads((out / "details" / f"{326 % navigator.DETAIL_SHARDS:02d}.json").read_text(encoding="utf-8"))["326"]
            self.assertEqual(card["d"], "Бухгалтер Энди попадает в тюрьму")
            self.assertEqual(card["age"], 16)

    def test_rejects_bad_vote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "watched.txt")
            path.write_text("326:11", encoding="utf-8")
            with self.assertRaises(ValueError):
                navigator.read_watched(path)


if __name__ == "__main__":
    unittest.main()
