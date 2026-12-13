import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import monitor
from monitor import decode_html, extract_article, is_relevant, parse_appointments, parse_listing


CONFIG = {
    "title_keywords": ["纪念币", "纪念钞", "贺岁币", "贺岁钞"],
    "action_keywords": ["预约", "兑换"],
    "exclude_keywords": ["兑换进度", "进度情况", "进度表"],
}


class MonitorTests(unittest.TestCase):
    def test_relevant_title(self):
        self.assertTrue(is_relevant("关于2026年贺岁普通纪念币预约兑换的公告", CONFIG))
        self.assertTrue(is_relevant("关于开展普通纪念币余量兑换的公告", CONFIG))
        self.assertFalse(is_relevant("普通纪念币余量兑换进度表", CONFIG))
        self.assertFalse(is_relevant("关于系统升级的公告", CONFIG))
        self.assertFalse(is_relevant("贵金属纪念币销售页面", CONFIG))

    def test_parse_listing_resolves_links_and_deduplicates(self):
        html = """
        <a href="./2026/a.htm"><span>关于2026年贺岁普通纪念币</span>预约兑换的公告</a>
        <a href="./2026/a.htm">短标题</a>
        <a href="/progress.htm">普通纪念币余量兑换进度表</a>
        <a href="javascript:void(0)">普通纪念币预约兑换</a>
        """
        items = parse_listing(html, "https://example.com/list/index.html", CONFIG)
        self.assertEqual(
            items,
            {"https://example.com/list/2026/a.htm": "关于2026年贺岁普通纪念币预约兑换的公告"},
        )

    def test_extract_article_summary_and_region(self):
        html = """
        <html><body>
        <script>预约期：2099年1月1日</script>
        <h1>关于2026年贺岁币预约兑换的公告</h1>
        <p>承办地区包括辽宁省。</p>
        <p>（一）预约期：2026年1月13日22时至1月14日24时。</p>
        <p>（二）预约核实期：2026年1月17日至19日。</p>
        <p>（三）兑换期：2026年1月20日至26日。</p>
        </body></html>
        """
        allowed, summary = extract_article(html, "辽宁")
        self.assertTrue(allowed)
        self.assertIn("2026年1月13日22时", summary)
        self.assertIn("核实期", summary)
        self.assertIn("兑换期", summary)
        self.assertNotIn("2099", summary)

    def test_extract_article_rejects_other_region(self):
        allowed, summary = extract_article("<p>承办地区：北京市。</p>", "辽宁")
        self.assertFalse(allowed)
        self.assertEqual(summary, "")

    def test_decode_gb18030(self):
        text = "普通纪念币预约兑换公告"
        self.assertEqual(decode_html(text.encode("gb18030"), "gb2312"), text)

    def test_parse_appointments(self):
        html = """
        <p>2026年贺岁币线上预约期：2026年1月13日22时至1月14日24时。</p>
        <p>2026年贺岁钞线上预约期：2026年1月13日22时30分至1月14日24时。</p>
        <p>预约期结束后，核实期为2026年1月17日9时。</p>
        <p>预约记录修改和撤销时间为2026年1月14日9时。</p>
        <p>中国京剧艺术普通纪念币预约期为：2026年11月17日22:00:00—11月18日24:00:00。</p>
        """
        appointments = parse_appointments(html, "默认标题")
        self.assertEqual(
            [item["start"] for item in appointments],
            [
                "2026-01-13T22:00:00+08:00",
                "2026-01-13T22:30:00+08:00",
                "2026-11-17T22:00:00+08:00",
            ],
        )
        self.assertEqual(appointments[0]["label"], "2026年贺岁币")
        self.assertEqual(appointments[1]["label"], "2026年贺岁钞")

    def test_due_reminder_is_sent_only_once(self):
        state = {
            "items": {
                "https://example.com/a.htm": {
                    "source": "建设银行辽宁省分行",
                    "title": "贺岁币预约公告",
                    "appointments": [
                        {"start": "2026-01-13T22:00:00+08:00", "label": "2026年贺岁币"}
                    ],
                }
            }
        }
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(monitor, "STATE_PATH", Path(directory) / "state.json"),
                patch.object(monitor, "push_bark") as push,
            ):
                monitor.send_due_reminders(
                    state, datetime(2026, 1, 13, 21, 49, tzinfo=monitor.CHINA_TZ)
                )
                push.assert_not_called()

                due_time = datetime(2026, 1, 13, 21, 50, tzinfo=monitor.CHINA_TZ)
                monitor.send_due_reminders(state, due_time)
                self.assertEqual(push.call_count, 1)
                self.assertEqual(push.call_args.args[0], "预约即将开始（前10分钟提醒）")
                self.assertIn("reminded_at", state["items"]["https://example.com/a.htm"]["appointments"][0])

                monitor.send_due_reminders(state, due_time)
                self.assertEqual(push.call_count, 1)

    def test_scheduled_sources_are_checked_after_eight_once_daily(self):
        state = {
            "version": monitor.STATE_VERSION,
            "initialized": True,
            "last_check_date": "2026-01-13",
            "items": {},
        }
        with (
            patch.object(monitor, "load_state", return_value=state),
            patch.object(monitor, "run_monitor") as daily_check,
            patch.object(monitor, "send_due_reminders") as due_reminders,
            patch.dict(monitor.os.environ, {"BARK_URL": "https://bark.example/test"}),
        ):
            monitor.run_scheduled({}, datetime(2026, 1, 14, 7, 59, tzinfo=monitor.CHINA_TZ))
            daily_check.assert_not_called()
            due_reminders.assert_called_once()

            monitor.run_scheduled({}, datetime(2026, 1, 14, 8, 0, tzinfo=monitor.CHINA_TZ))
            daily_check.assert_called_once_with({})

    def test_first_run_new_item_deduplication_and_update(self):
        config = {**CONFIG, "sources": [{"name": "测试来源", "url": "https://example.com/list"}]}
        listing = {
            "html": '<a href="/a.htm">关于2026年贺岁普通纪念币预约兑换的公告</a>'
        }

        def fake_fetch(url, verify_tls=True, legacy_tls=False):
            if url == config["sources"][0]["url"]:
                return listing["html"]
            return "<p>预约期：2026年1月13日22时至14日24时。</p>"

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "state.json"
            with (
                patch.object(monitor, "STATE_PATH", state_path),
                patch.object(monitor, "fetch_text", side_effect=fake_fetch),
                patch.object(monitor, "push_bark") as push,
                patch.dict(monitor.os.environ, {"BARK_URL": "https://bark.example/test"}),
            ):
                monitor.run_monitor(config)
                self.assertEqual(push.call_count, 1)
                self.assertIn("已启动", push.call_args.args[0])
                self.assertTrue(monitor.load_state()["initialized"])

                push.reset_mock()
                monitor.run_monitor(config)
                push.assert_not_called()

                listing["html"] += '<a href="/b.htm">关于京剧艺术普通纪念币预约兑换的公告</a>'
                monitor.run_monitor(config)
                self.assertEqual(push.call_count, 1)
                self.assertEqual(push.call_args.args[0], "发现新的纪念币预约公告")

                push.reset_mock()
                monitor.run_monitor(config)
                push.assert_not_called()

                listing["html"] = listing["html"].replace(
                    "关于京剧艺术普通纪念币预约兑换的公告",
                    "关于京剧艺术普通纪念币预约兑换的公告（更新）",
                )
                monitor.run_monitor(config)
                self.assertEqual(push.call_count, 1)
                self.assertEqual(push.call_args.args[0], "纪念币预约公告更新")


if __name__ == "__main__":
    unittest.main()
