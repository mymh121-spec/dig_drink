import csv
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from app import App, CatalogDialog
from at_catalog import AtCatalogDialog, at_request, read_at_csv, search_at
from catalog import load_catalog
from drink_request import recommend


class PublicCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "public.csv"
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(("제품명", "양조장", "성분1", "성분2", "알콜도수1", "알콜도수2", "용량1", "용량2", "제품소개"))
        writer.writerows([
            ("가상 사과술", "시험 양조장", "과실주", "", "12", "15", "375", "700", "자료 첫 줄,\n둘째 줄"),
            ("가상 사과술", "", "증류주", "", "40", "", "", "", ""),
            ("노을", "별빛 양조장", "약주", "새 표기", "13", "", "375", "", "사과를 묘사한 가상 문장"),
        ])
        self.csv = buffer.getvalue()

    def test_offline_reader_preserves_original_rows_and_separate_measures(self):
        for encoding in ("cp949", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                data = self.csv.encode(encoding)
                self.path.write_bytes(data)
                rows = read_at_csv(self.path)
                self.assertEqual([r.row_number for r in search_at(rows, "사과")], [1, 2])
                self.assertEqual(search_at(rows, "시험양조장 과실주"), [rows[0]])
                self.assertEqual(search_at(rows, "사과술을"), rows[:2])
                self.assertEqual(search_at(rows, "노을"), rows[2:])
                self.assertEqual(rows[0].strengths, ("12", "15"))
                self.assertEqual(rows[0].volumes, ("375", "700"))
                self.assertIn("\n", rows[0].description)
                self.assertEqual(rows[1].volumes, ())
                self.assertEqual(rows[2].styles, ("약주",))
                self.assertEqual(rows[2].unclassified, ("새 표기",))
                self.assertEqual(search_at(rows, "새 표기"), [])
                self.assertEqual(self.path.read_bytes(), data)

    def test_bad_replacement_and_cancel_keep_previously_loaded_rows(self):
        self.path.write_text(self.csv, encoding="utf-8")
        dialog = object.__new__(AtCatalogDialog)
        dialog.records = read_at_csv(self.path)
        dialog.path, dialog.status, dialog.refresh = self.path, Mock(), Mock()
        before = dialog.records
        bad = self.path.with_name("bad.csv")
        for content in ("제품명,원재료\n술,쌀", self.csv + "열,누락\n", self.csv + '"닫히지 않은 따옴표'):
            bad.write_text(content, encoding="utf-8")
            with patch("at_catalog.filedialog.askopenfilename", return_value=str(bad)):
                dialog.select_file()
            self.assertIs(dialog.records, before)
            self.assertEqual(dialog.path, self.path)
            self.assertIn("읽지 못했습니다", dialog.status.set.call_args.args[0])
        with patch("at_catalog.filedialog.askopenfilename", return_value=""):
            dialog.select_file()
        dialog.refresh.assert_not_called()

    def test_home_and_catalog_route_public_lookup_separately_from_recommendations(self):
        request = "aT 전통주 자료에서 예산사과와인 증류주 찾아줘"
        self.assertIsNone(at_request("전통주 찾아줘"))
        self.assertEqual(at_request("전통주 CSV 열어줘"), "")
        home = object.__new__(App)
        home.request_text, home.show_at_data = Mock(), Mock()
        home.request_text.get.return_value = request
        self.assertEqual(home.ask_for_drink(), "break")
        home.show_at_data.assert_called_once_with("예산사과와인 증류주")
        dialog = object.__new__(CatalogDialog)
        dialog.request_text, dialog.open_at = Mock(), Mock()
        dialog.matches = ["기존 후보"]
        dialog.submit_request(request)
        dialog.open_at.assert_called_once_with("예산사과와인 증류주")
        self.assertEqual(dialog.matches, ["기존 후보"])

    def test_bundled_ingredient_search_uses_verified_maker_data(self):
        [product] = recommend(load_catalog(), "솔잎을 넣은 약주 찾아줘").products
        self.assertEqual(product.catalog_id, "solsongju-13")
        self.assertIn("송순", product.ingredient_tags)
        self.assertEqual(product.flavor_tags, ("솔향",))
        self.assertTrue(product.traditional_liquor_source)
        self.assertIsNone(product.price)
