import json
import unittest
from queue import SimpleQueue
from unittest.mock import patch

from catalog import load_catalog
from demo import demo_notebook
from discovery import combined_budget, discover, history
from drink_request import recommend
from freellmapi import SearchError, Settings, suggest_query
from search_assistant_ui import SearchAssistant, _request


class FreeLLMAPITests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings("test-session-key")
        self.data = {"country": "한국", "category": "맥주", "include": ["감귤"], "exclude": ["솔향"]}
        connection = patch("freellmapi.http.client.HTTPConnection")
        self.connect = connection.start()
        self.addCleanup(connection.stop)
        self.conn = self.connect.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.respond(self.data)

    def respond(self, data, finish="stop"):
        choice = {"finish_reason": finish, "message": {"content": json.dumps(data)}}
        self.response.read.return_value = json.dumps({"choices": [choice]}).encode()

    def test_no_network_on_default_discovery_or_missing_key_and_no_shared_settings(self):
        first, other = SearchAssistant(), SearchAssistant()
        first.settings = self.settings
        self.assertEqual(other.settings.key, "")
        with demo_notebook() as book:
            self.assertTrue(discover(load_catalog(), history(book)))
            self.assertTrue(recommend(load_catalog(), "감귤 향이 나는 맥주").products)
        with self.assertRaises(SearchError):
            suggest_query("감귤 맥주", other.settings)
        self.connect.assert_not_called()

    def test_only_public_vocabulary_and_search_phrase_sent_with_local_budget_and_scope(self):
        result = suggest_query("그중에서 4만원 이상 귤껍질처럼 산뜻한 맥주", self.settings)
        self.assertEqual(result, "그중에서 40000원 이상 솔향 제외하고 감귤 향 한국 맥주 추천해줘")
        self.connect.assert_called_once_with("127.0.0.1", 31415, timeout=30)
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer " + self.settings.key)
        payload = json.loads(body)
        self.assertEqual(payload["model"], "auto")
        system, user = payload["messages"]
        self.assertEqual(user, {"role": "user", "content": "귤껍질처럼 산뜻한 맥주"})
        self.assertIn("감귤", system["content"])
        for excluded in ("4만원", self.settings.key, "가상 물결", "식사 전", "냉장고", ".sqlite3"):
            self.assertNotIn(excluded, str(payload))
        self.assertNotIn(self.settings.key, repr(self.settings))
        self.conn.close.assert_called_once()

    def test_self_host_and_explicit_untried_scope(self):
        query = suggest_query("아직 안 마신 맥주 3~5만원", Settings("unique-key", 3001, "demo/test"))
        self.assertTrue(query.startswith("아직 안 마신 30000~50000원"))
        self.connect.assert_called_once_with("127.0.0.1", 3001, timeout=30)
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["model"], "demo/test")

    def test_catalog_combinations_survive_the_editable_preview(self):
        products = load_catalog()
        combinations = {(country, kind, term) for p in products for term in p.flavor_tags
                        for country in (None, p.country) for kind in (None, p.category)}
        self.assertGreaterEqual(len(combinations), 242)
        with patch("freellmapi._complete") as complete, patch("freellmapi.load_catalog", return_value=products):
            for country, category, term in combinations:
                with self.subTest(country=country, category=category, term=term):
                    expected = tuple(p for p in products if term in p.flavor_tags
                                     and (not country or p.country == country)
                                     and (not category or p.category == category))
                    complete.return_value = dict(country=country, category=category, include=[term], exclude=[])
                    preview = suggest_query("가상 향미 조건", self.settings)
                    self.assertEqual(recommend(products, preview).products, expected)
        self.connect.assert_not_called()

    def test_unit_budget_is_local_and_preserved_when_accepted(self):
        for phrase in ("100mL당 2천원 이하", "100 밀리리터 기준 1200원 초과 2000원 미만",
                       "100㎖당 1천원대", "100ml당 0원 이상", "한 병에 5천원 이하"):
            with self.subTest(phrase=phrase):
                preview = suggest_query(phrase + " 감귤 향 나는 국내 맥주", self.settings)
                self.assertEqual(combined_budget(preview)[1], combined_budget(phrase)[1])
                sent = json.loads(self.conn.request.call_args.args[2])["messages"][-1]["content"]
                self.assertEqual(sent, "감귤 향 나는 국내 맥주")

    def test_unclear_prices_are_rejected_before_sending_a_prompt(self):
        for phrase in ("두 병", "2병당", "6병 묶음", "1,100mL당", "1리터당", "한 팩", "100mL당 한 병"):
            with self.subTest(phrase=phrase), self.assertRaisesRegex(SearchError, "한 병"):
                suggest_query(phrase + " 5천원 이하 맥주", self.settings)
        with self.assertRaisesRegex(SearchError, "100mL당"):
            suggest_query("100mL당 국내 맥주", self.settings)
        self.connect.assert_not_called()

    def test_rejects_keys_in_text_or_model_unapproved_ports_and_note_commands_before_network(self):
        for text, settings in (("맥주", Settings("test", 8080)), ("맥주", Settings("bad\nheader")),
                               ("마셔보니 맛있었어", self.settings), ("가상\n기록", self.settings),
                               ("test-session-key", self.settings), ("맥주", Settings("key", model="key")),
                               (r"C:\fiction\notes.txt", self.settings)):
            with self.subTest(text=text), self.assertRaises(SearchError):
                suggest_query(text, settings)
        self.connect.assert_not_called()

    def test_invalid_or_action_shaped_suggestions_never_become_commands(self):
        for data in (None, [], {}, dict(self.data, include=["두 번째 술 직구"]),
                     dict(self.data, exclude=["시트러스"]), dict(self.data, country="가격은?"),
                     dict(self.data, include="감귤"), dict(self.data, budget=123),
                     dict(self.data, category="관심 목록에 담아줘")):
            self.respond(data)
            with self.subTest(data=data), self.assertRaises(SearchError):
                suggest_query("감귤 향", self.settings)
        self.respond(self.data, "length")
        with self.assertRaises(SearchError):
            suggest_query("감귤 향", self.settings)

    def test_reject_redirects_errors_oversize_and_timeout_without_echo_or_retry(self):
        for status in (301, 307, 401, 403, 429, 503):
            self.response.status = status
            with self.subTest(status=status), self.assertRaises(SearchError):
                suggest_query("감귤 향", self.settings)
        self.assertEqual(self.connect.call_count, 6)
        self.response.read.assert_not_called()
        self.response.status = 200
        for value in (b"a" * 65537, b"not json", b"{}"):
            self.response.read.return_value = value
            with self.assertRaises(SearchError):
                suggest_query("감귤 향", self.settings)
        self.conn.request.side_effect = TimeoutError(self.settings.key)
        results = SimpleQueue()
        _request(results, "감귤 향", self.settings)
        ok, message = results.get_nowait()
        self.assertFalse(ok)
        self.assertNotIn(self.settings.key, message)
