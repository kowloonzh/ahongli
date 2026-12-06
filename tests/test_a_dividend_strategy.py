import importlib.util
import inspect
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
SCRIPT = ROOT / "scripts" / "run_a_dividend_strategy.py"


def load_module():
    spec = importlib.util.spec_from_file_location("run_a_dividend_strategy", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class ADividendStrategyTest(unittest.TestCase):
    def test_data_root_defaults_outside_project_local_skill_installation(self):
        module = load_module()
        resolver = getattr(module, "resolve_data_root", None)
        self.assertTrue(callable(resolver), "缺少持久数据根目录解析函数")

        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace" / "hongli"
            skill_dir = workspace / ".agents" / "skills" / "ahongli"
            skill_dir.mkdir(parents=True)

            result = resolver(
                environ={},
                cwd=skill_dir,
                invocation_skill_dir=skill_dir,
            )

        self.assertEqual(result, (workspace / "data").resolve())

    def test_explicit_data_root_precedes_environment_and_workspace_defaults(self):
        module = load_module()
        resolver = getattr(module, "resolve_data_root", None)
        self.assertTrue(callable(resolver), "缺少持久数据根目录解析函数")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            explicit = base / "explicit-data"
            environment = base / "environment-data"
            result = resolver(
                explicit,
                environ={"AHONGLI_DATA_ROOT": str(environment)},
                cwd=base / "cwd",
                invocation_skill_dir=base / "skill",
            )

        self.assertEqual(result, explicit.resolve())

    def test_global_skill_installation_uses_invoking_project_data_directory(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "home"
            project = base / "workspace" / "hongli"
            global_skill = home / ".agents" / "skills" / "ahongli"
            global_skill.mkdir(parents=True)
            project.mkdir(parents=True)

            result = module.resolve_data_root(
                environ={"HOME": str(home)},
                cwd=project,
                invocation_skill_dir=global_skill,
            )

        self.assertEqual(result, (project / "data").resolve())

    def test_pipeline_passes_resolved_data_root_to_formal_stage(self):
        module = load_module()
        self.assertIn("data_root", inspect.signature(module.run_pipeline).parameters)
        observed = {}

        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / "persistent-data"

            def run_formal(run_date, **kwargs):
                observed.update(kwargs)
                return data_root / "a_dividend_outputs" / run_date

            result = module.run_pipeline(
                "20260905",
                data_root=data_root,
                skip_forward_dividend=True,
                strategy_runner=run_formal,
            )

        self.assertEqual(observed["data_root"], data_root.resolve())
        self.assertEqual(result["output_dir"], data_root / "a_dividend_outputs" / "20260905")

    def test_cli_accepts_explicit_persistent_data_root(self):
        module = load_module()
        parser = module.build_argument_parser()
        self.assertIn("data_root", {action.dest for action in parser._actions})

        args = parser.parse_args(["--run-date", "20260905", "--data-root", "/tmp/hongli-data"])

        self.assertEqual(args.data_root, Path("/tmp/hongli-data"))

    def test_default_pipeline_runs_forward_analysis_after_formal_outputs(self):
        module = load_module()
        pipeline = getattr(module, "run_pipeline", None)
        self.assertTrue(callable(pipeline), "缺少默认两阶段编排函数")
        events = []

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "20260905"
            output.mkdir()
            top10 = output / "hs300-dividend-top10-20260905.csv"

            def run_formal(run_date, **kwargs):
                events.append(("formal", run_date))
                top10.write_text("rank,ts_code,name,selected\n", encoding="utf-8")
                return output

            class ForwardModule:
                @staticmethod
                def run_forward_analysis(**kwargs):
                    events.append(("forward", kwargs["run_date"], kwargs["top10_path"]))
                    return {"status": {"status": "success"}, "rows": []}

                @staticmethod
                def format_console_top10(rows, *, run_date):
                    return f"forward table {run_date}"

            result = pipeline(
                "20260905",
                emit_forward_table=False,
                strategy_runner=run_formal,
                forward_module_loader=lambda: ForwardModule,
            )

        self.assertEqual(events, [("formal", "20260905"), ("forward", "20260905", top10)])
        self.assertEqual(result["output_dir"], output)
        self.assertEqual(result["forward"]["status"]["status"], "success")
        self.assertEqual(result["forward_console"], "forward table 20260905")

    def test_default_pipeline_prints_forward_top10_after_analysis(self):
        module = load_module()

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "20260905"
            output.mkdir()
            (output / "hs300-dividend-top10-20260905.csv").write_text(
                "rank,ts_code,name,selected\n",
                encoding="utf-8",
            )

            class ForwardModule:
                @staticmethod
                def run_forward_analysis(**kwargs):
                    return {"status": {"status": "success"}, "rows": []}

                @staticmethod
                def format_console_top10(rows, *, run_date):
                    return "排名 | 公司 | 股价 | 预期DPS | 预期股息率 | 当前位置"

            with patch("builtins.print") as print_output:
                module.run_pipeline(
                    "20260905",
                    strategy_runner=lambda run_date, **kwargs: output,
                    forward_module_loader=lambda: ForwardModule,
                )

        print_output.assert_called_once_with("排名 | 公司 | 股价 | 预期DPS | 预期股息率 | 当前位置")

    def test_default_pipeline_can_explicitly_skip_forward_analysis(self):
        module = load_module()
        pipeline = getattr(module, "run_pipeline", None)
        self.assertTrue(callable(pipeline), "缺少默认两阶段编排函数")

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "20260905"

            result = pipeline(
                "20260905",
                skip_forward_dividend=True,
                strategy_runner=lambda run_date, **kwargs: output,
                forward_module_loader=lambda: self.fail("跳过前瞻时不应加载前瞻模块"),
            )

        self.assertEqual(result["output_dir"], output)
        self.assertIsNone(result["forward"])
        self.assertEqual(result["forward_console"], "")

    def test_cli_defaults_to_two_stage_pipeline(self):
        module = load_module()
        output = Path("/tmp/ahongli-test-output")
        pipeline_result = {"output_dir": output, "forward": None, "forward_console": ""}

        with (
            patch.object(module, "run_pipeline", return_value=pipeline_result) as run_pipeline,
            patch.object(module, "run_strategy", return_value=output),
            patch.object(sys, "argv", ["run_a_dividend_strategy.py", "--run-date", "20260905"]),
            patch("builtins.print"),
        ):
            exit_code = module.main()

        self.assertEqual(exit_code, 0)
        run_pipeline.assert_called_once()
        self.assertEqual(run_pipeline.call_args.args[0], "20260905")
        self.assertFalse(run_pipeline.call_args.kwargs["skip_forward_dividend"])
        self.assertEqual(run_pipeline.call_args.kwargs.get("emit_forward_table"), False)

    def test_cli_parser_has_explicit_forward_opt_out(self):
        module = load_module()
        build_parser = getattr(module, "build_argument_parser", None)
        self.assertTrue(callable(build_parser), "缺少CLI参数构建函数")

        args = build_parser().parse_args(["--run-date", "20260905", "--skip-forward-dividend"])

        self.assertTrue(args.skip_forward_dividend)

    def test_cli_prints_forward_status_and_expected_yield_table(self):
        module = load_module()
        pipeline_result = {
            "output_dir": Path("/tmp/ahongli-test-output"),
            "forward": {"status": {"status": "success"}, "rows": []},
            "forward_console": "排名 | 公司 | 预期分红 | 预期股息率",
        }

        with (
            patch.object(module, "run_pipeline", return_value=pipeline_result),
            patch("builtins.print") as print_output,
        ):
            exit_code = module.main(["--run-date", "20260905"])

        self.assertEqual(exit_code, 0)
        rendered = "\n".join(str(call.args[0]) if call.args else "" for call in print_output.call_args_list)
        self.assertIn('"status": "success"', rendered)
        self.assertIn("预期股息率", rendered)

    def test_forward_module_loader_loads_independent_runner(self):
        module = load_module()
        loader = getattr(module, "_load_forward_dividend_module", None)
        self.assertTrue(callable(loader), "缺少前瞻runner加载函数")

        forward_module = loader()

        self.assertTrue(callable(forward_module.run_forward_analysis))
        self.assertTrue(callable(forward_module.format_console_top10))

    def test_default_universe_is_hs300(self):
        module = load_module()

        self.assertEqual(getattr(module, "INDEX_CODE", None), "000300.SH")
        self.assertEqual(getattr(module, "INDEX_NAME", None), "沪深300")
        self.assertEqual(module.output_dir("20260806").parent.name, "a_dividend_outputs")

    def test_build_latest_constituents_requires_complete_hs300_snapshot(self):
        module = load_module()
        weights = pd.DataFrame(
            [
                {
                    "index_code": "000300.SH",
                    "con_code": f"{index:06d}.SZ",
                    "trade_date": "20260731",
                    "weight": str(300 - index),
                }
                for index in range(300)
            ]
        )
        basic = pd.DataFrame(
            [
                {
                    "ts_code": f"{index:06d}.SZ",
                    "symbol": f"{index:06d}",
                    "name": f"公司{index}",
                    "area": "测试",
                    "industry": "测试行业",
                    "market": "主板",
                    "list_date": "20000101",
                }
                for index in range(300)
            ]
        )

        builder = getattr(module, "build_latest_constituents", None)
        self.assertTrue(callable(builder), "缺少沪深300成分股标准化函数")
        result = builder(weights, basic, "20260806")

        self.assertEqual(len(result), 300)
        self.assertEqual(result.iloc[0]["index_code"], "000300.SH")
        self.assertEqual(result.iloc[0]["name"], "公司0")

    def test_unmatched_constituent_reports_original_code(self):
        module = load_module()
        weights = pd.DataFrame([{"con_code": "601059.SH", "trade_date": "20260930", "weight": 1}])
        basic = pd.DataFrame([{"ts_code": "002294.SZ"}])
        with self.assertRaisesRegex(RuntimeError, "601059.SH.*临时调整"):
            module.build_latest_constituents(weights, basic, "20261030")

    def test_profile_introduction_is_mandatory(self):
        module = load_module()
        constituents = pd.DataFrame([{"ts_code": "002294.SZ"}])
        profiles = pd.DataFrame([{"ts_code": "002294.SZ", "main_business": "业务", "business_scope": "范围", "introduction": ""}])
        with self.assertRaisesRegex(RuntimeError, "002294.SZ"):
            module.enrich_constituents_with_company_profiles(constituents, profiles)

    def test_csi_constituents_reject_stale_and_future_snapshots(self):
        module = load_module()
        class Client:
            def trade_cal(self, **kwargs):
                return pd.DataFrame([{"cal_date": d} for d in ("20261028", "20261029", "20261030")])
        class Response:
            content = b"source"
            def raise_for_status(self):
                pass
        frame = pd.DataFrame([{"日期Date": "20261029", "指数代码 Index Code": "000300", "成份券代码Constituent Code": "002294", "交易所Exchange": "深圳证券交易所"}])
        with tempfile.TemporaryDirectory() as tmp, patch.object(module.requests, "get", return_value=Response()), patch.object(module.pd, "read_excel", return_value=frame), patch.object(module, "EXPECTED_CONSTITUENT_COUNT", 1):
            result = module.fetch_current_constituents(Client(), "20261030", Path(tmp))
            self.assertEqual(result.iloc[0]["trade_date"], "20261029")
            metadata = json.loads((Path(tmp) / "csi_constituents_source.json").read_text())
            self.assertEqual(metadata["lag_trading_days"], 1)
            self.assertTrue(metadata["warning"])
            frame.loc[0, "日期Date"] = "20261028"
            with self.assertRaisesRegex(RuntimeError, "20261030"):
                module.fetch_current_constituents(Client(), "20261030", Path(tmp))
            frame.loc[0, "日期Date"] = "20261102"
            with self.assertRaisesRegex(RuntimeError, "20261030"):
                module.fetch_current_constituents(Client(), "20261030", Path(tmp))

    def test_csi_constituents_reuse_valid_archive_retry_and_reject_tampering(self):
        module = load_module()
        class Client:
            def trade_cal(self, **kwargs):
                return pd.DataFrame([{"cal_date": d} for d in ("20261029", "20261030")])
        class Response:
            content = b"source"
            def raise_for_status(self):
                pass
        frame = pd.DataFrame([{"日期Date": "20261030", "指数代码 Index Code": "000300", "成份券代码Constituent Code": "600036", "交易所Exchange": "上海证券交易所"}])
        timeout = module.requests.exceptions.ReadTimeout("slow")
        with tempfile.TemporaryDirectory() as tmp, patch.object(module.pd, "read_excel", return_value=frame), \
                patch.object(module, "EXPECTED_CONSTITUENT_COUNT", 1), patch.object(module.time, "sleep") as sleep:
            market = Path(tmp)
            with patch.object(module.requests, "get", side_effect=[timeout, Response()]) as get:
                module.fetch_current_constituents(Client(), "20261101", market)
            self.assertEqual(get.call_count, 2)
            sleep.assert_called_once()

            with patch.object(module.requests, "get", side_effect=AssertionError("must not download")):
                result = module.fetch_current_constituents(Client(), "20261101", market)
            self.assertEqual(result.iloc[0]["trade_date"], "20261030")

            (market / "csi_constituents_source.xls").write_bytes(b"tampered")
            with patch.object(module.requests, "get", return_value=Response()) as get:
                module.fetch_current_constituents(Client(), "20261101", market)
            get.assert_called_once()
            self.assertEqual((market / "csi_constituents_source.xls").read_bytes(), b"source")

            with patch.object(module.requests, "get", side_effect=timeout), self.assertRaisesRegex(RuntimeError, "已重试3次"):
                (market / "csi_constituents_source.json").unlink()
                module.fetch_current_constituents(Client(), "20261101", market)

    def test_fetch_market_data_uses_hs300_index_and_writes_required_files(self):
        module = load_module()

        class FakePro:
            requested_index_code = ""

            def index_weight(self, **kwargs):
                self.requested_index_code = kwargs["index_code"]
                return pd.DataFrame(
                    [
                        {
                            "index_code": "000300.SH",
                            "con_code": "000001.SZ",
                            "trade_date": "20260731",
                            "weight": "60",
                        },
                        {
                            "index_code": "000300.SH",
                            "con_code": "600000.SH",
                            "trade_date": "20260731",
                            "weight": "40",
                        },
                    ]
                )

            def stock_basic(self, **kwargs):
                return pd.DataFrame(
                    [
                        {
                            "ts_code": "000001.SZ",
                            "symbol": "000001",
                            "name": "平安银行",
                            "area": "深圳",
                            "industry": "银行",
                            "market": "主板",
                            "list_date": "19910403",
                        },
                        {
                            "ts_code": "600000.SH",
                            "symbol": "600000",
                            "name": "浦发银行",
                            "area": "上海",
                            "industry": "银行",
                            "market": "主板",
                            "list_date": "19991110",
                        },
                    ]
                )

            def stock_company(self, **kwargs):
                exchange = kwargs["exchange"]
                rows = {
                    "SZSE": [
                        {
                            "ts_code": "000001.SZ",
                            "exchange": "SZSE",
                            "introduction": "全国性股份制银行",
                            "main_business": "商业银行业务",
                            "business_scope": "吸收公众存款、发放贷款",
                        }
                    ],
                    "SSE": [
                        {
                            "ts_code": "600000.SH",
                            "exchange": "SSE",
                            "introduction": "全国性股份制银行",
                            "main_business": "商业银行业务",
                            "business_scope": "吸收公众存款、发放贷款",
                        }
                    ],
                }
                return pd.DataFrame(rows[exchange])

            def daily(self, **kwargs):
                return pd.DataFrame(
                    [
                        {
                            "ts_code": kwargs["ts_code"],
                            "trade_date": "20260731",
                            "close": "10",
                            "low": "9",
                            "high": "11",
                        }
                    ]
                )

            def daily_basic(self, **kwargs):
                return pd.DataFrame(
                    [
                        {
                            "ts_code": kwargs["ts_code"],
                            "trade_date": "20260731",
                            "dv_ttm": "4",
                        }
                    ]
                )

        fetcher = getattr(module, "fetch_hs300_market_data", None)
        self.assertTrue(callable(fetcher), "缺少沪深300行情抓取函数")
        fake = FakePro()
        membership = pd.DataFrame([
            {"index_code": "000300.SH", "con_code": "000001.SZ", "trade_date": "20260806"},
            {"index_code": "000300.SH", "con_code": "600000.SH", "trade_date": "20260806"},
        ])
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            module, "EXPECTED_CONSTITUENT_COUNT", 2
        ), patch.object(module, "fetch_current_constituents", return_value=membership):
            market = Path(tmp) / "market_data"
            fetcher(
                "20260806",
                start_market="20210806",
                sleep_seconds=0,
                pro=fake,
                market_dir=market,
            )

            self.assertEqual(fake.requested_index_code, "000300.SH")
            constituents = pd.read_csv(market / "constituents.csv")
            self.assertEqual(len(constituents), 2)
            self.assertEqual(set(constituents["main_business"]), {"商业银行业务"})
            self.assertTrue(constituents["business_scope"].str.contains("发放贷款").all())
            self.assertTrue(constituents["introduction"].str.contains("股份制银行").all())
            daily_files = [
                path
                for path in market.glob("daily_*.csv")
                if not path.name.startswith("daily_basic_")
            ]
            self.assertEqual(len(daily_files), 2)
            self.assertEqual(len(list(market.glob("daily_basic_*.csv"))), 2)

    def test_fetch_market_data_uses_bounded_parallel_requests_when_requested(self):
        module = load_module()

        class FakePro:
            active = 0
            max_active = 0
            lock = threading.Lock()

            def index_weight(self, **kwargs):
                return pd.DataFrame(
                    [
                        {
                            "index_code": "000300.SH",
                            "con_code": f"60000{index}.SH",
                            "trade_date": "20260807",
                            "weight": str(3 - index),
                        }
                        for index in range(3)
                    ]
                )

            def stock_basic(self, **kwargs):
                return pd.DataFrame(
                    [
                        {
                            "ts_code": f"60000{index}.SH",
                            "symbol": f"60000{index}",
                            "name": f"公司{index}",
                            "area": "测试",
                            "industry": "测试",
                            "market": "主板",
                            "list_date": "20000101",
                        }
                        for index in range(3)
                    ]
                )

            def stock_company(self, **kwargs):
                suffix = ".SH" if kwargs["exchange"] == "SSE" else ".SZ"
                rows = []
                for index in range(3):
                    ts_code = f"60000{index}.SH"
                    if ts_code.endswith(suffix):
                        rows.append(
                            {
                                "ts_code": ts_code,
                                "exchange": kwargs["exchange"],
                                "introduction": f"公司{index}介绍",
                                "main_business": f"公司{index}主营业务",
                                "business_scope": f"公司{index}经营范围",
                            }
                        )
                return pd.DataFrame(rows)

            def _response(self, interface, **kwargs):
                with self.lock:
                    self.active += 1
                    self.max_active = max(self.max_active, self.active)
                time.sleep(0.03)
                with self.lock:
                    self.active -= 1
                if interface == "daily":
                    return pd.DataFrame([
                        {"ts_code": kwargs["ts_code"], "trade_date": "20260807", "close": 10, "low": 9, "high": 11}
                    ])
                return pd.DataFrame([
                    {"ts_code": kwargs["ts_code"], "trade_date": "20260807", "dv_ttm": 4}
                ])

            def daily(self, **kwargs):
                return self._response("daily", **kwargs)

            def daily_basic(self, **kwargs):
                return self._response("daily_basic", **kwargs)

        fake = FakePro()
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            module, "EXPECTED_CONSTITUENT_COUNT", 3
        ), patch.object(module, "fetch_current_constituents", return_value=pd.DataFrame([
            {"index_code": "000300.SH", "con_code": f"60000{index}.SH", "trade_date": "20260810"}
            for index in range(3)
        ])):
            market = Path(tmp) / "market_data"
            module.fetch_hs300_market_data(
                "20260810",
                start_market="20210804",
                sleep_seconds=0,
                pro=fake,
                market_dir=market,
                max_workers=3,
            )

            self.assertGreaterEqual(fake.max_active, 2)
            self.assertEqual(len(list(market.glob("daily_*.csv"))), 6)

    def test_ensure_market_data_uses_local_hs300_fetcher(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            module, "fetch_hs300_market_data"
        ) as fetcher:
            data_root = Path(tmp) / "data"
            expected = data_root / "a_dividend_outputs" / "20260806" / "market_data"
            fetcher.return_value = expected

            try:
                result = module.ensure_market_data(
                    "20260806",
                    skip_fetch=False,
                    refresh_constituents=True,
                    sleep_seconds=0,
                    data_root=data_root,
                )
            except NameError as exc:
                self.fail(f"行情入口仍依赖旧A50模块：{exc}")

            self.assertEqual(result, expected)
            fetcher.assert_called_once()
            self.assertTrue(fetcher.call_args.kwargs["refresh_constituents"])
            self.assertEqual(fetcher.call_args.kwargs["market_dir"], expected)

    def test_dividend_preflight_requires_enough_valid_days_and_coverage(self):
        module = load_module()
        too_few = pd.DataFrame(
            {
                "trade_date": [f"day-{index}" for index in range(999)],
                "dv_ttm": [4.0] * 999,
            }
        )
        low_coverage = pd.DataFrame(
            {
                "trade_date": [f"day-{index}" for index in range(1300)],
                "dv_ttm": [4.0] * 1000 + [None] * 300,
            }
        )
        sufficient = pd.DataFrame(
            {
                "trade_date": [f"day-{index}" for index in range(1200)],
                "dv_ttm": [4.0] * 1000 + [None] * 200,
            }
        )

        too_few_profile = module.dividend_yield_profile(too_few)
        low_coverage_profile = module.dividend_yield_profile(low_coverage)
        sufficient_profile = module.dividend_yield_profile(sufficient)

        self.assertEqual(too_few_profile.get("dividend_yield_valid_days_5y"), 999)
        self.assertFalse(too_few_profile.get("dividend_yield_data_sufficient"))
        self.assertFalse(too_few_profile["long_term_dividend_above_3"])
        self.assertAlmostEqual(
            low_coverage_profile.get("dividend_yield_data_coverage_5y"), 1000 / 1300, places=4
        )
        self.assertFalse(low_coverage_profile.get("dividend_yield_data_sufficient"))
        self.assertFalse(low_coverage_profile["long_term_dividend_above_3"])
        self.assertTrue(sufficient_profile.get("dividend_yield_data_sufficient"))
        self.assertTrue(sufficient_profile["long_term_dividend_above_3"])

    def test_blank_yield_on_trading_day_counts_as_zero_and_missing_close_is_undetermined(self):
        module = load_module()
        frame = pd.DataFrame(
            {
                "trade_date": [f"{index:08d}" for index in range(1250)],
                "close": [10.0] * 1000 + [10.0] * 200 + [None] * 50,
                "dv_ttm": [4.0] * 1000 + [None] * 250,
            }
        )

        profile = module.dividend_yield_profile(frame)

        self.assertEqual(profile["dividend_yield_valid_days_5y"], 1200)
        self.assertAlmostEqual(profile["dividend_yield_data_coverage_5y"], 0.96)
        self.assertAlmostEqual(profile["dividend_yield_ge3_ratio"], 1000 / 1200, places=4)
        self.assertEqual(profile["dividend_yield_min_5y"], 0.0)
        self.assertIsNone(profile["current_dividend_yield"])
        self.assertTrue(profile["long_term_dividend_above_3"])

        stopped = frame.assign(close=[10.0] * 1250)
        stopped_profile = module.dividend_yield_profile(stopped)
        self.assertEqual(stopped_profile["current_dividend_yield"], 0.0)
        self.assertAlmostEqual(stopped_profile["dividend_yield_ge3_ratio"], 0.80)
        self.assertTrue(stopped_profile["long_term_dividend_above_3"])

    def test_dividend_yield_entry_boundary_is_eighty_percent(self):
        module = load_module()

        def profile(ge3_days: int, total: int = 1000):
            return module.dividend_yield_profile(
                pd.DataFrame(
                    {
                        "trade_date": [f"{index:08d}" for index in range(total)],
                        "close": [10.0] * total,
                        "dv_ttm": [4.0] * ge3_days + [None] * (total - ge3_days),
                    }
                )
            )

        self.assertTrue(profile(800)["long_term_dividend_above_3"])
        self.assertFalse(profile(1999, total=2500)["long_term_dividend_above_3"])
        reason = module.evaluate_market_dividend_preconditions(
            {"current_price": 10, **profile(799)}
        )
        self.assertIn("低于80%", reason)

    def test_prior_formal_top10_members_are_retained_down_to_seventy_five_percent(self):
        module = load_module()
        frame = pd.DataFrame(
            {
                "trade_date": [f"{index:08d}" for index in range(1000)],
                "close": [10.0] * 1000,
                "dv_ttm": [None] * 220 + [4.0] * 780,
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp)
            outputs = data_root / module.OUTPUT_ROOT_NAME
            for run_date, codes in [
                ("20261001", ["600001.SH"]),
                ("20261030", ["600002.SH", "600003.SH"]),
                ("20261101", ["600009.SH"]),
            ]:
                (outputs / run_date).mkdir(parents=True)
                pd.DataFrame({"ts_code": codes}).to_csv(
                    outputs / run_date / f"hs300-dividend-top10-{run_date}.csv",
                    index=False,
                    encoding="utf-8-sig",
                )
            (outputs / "20261031_sim_yield_2_5pct").mkdir()
            empty = module.load_prior_formal_top("20261001", data_root=data_root)
            prior = module.load_prior_formal_top("20261101", data_root=data_root)

        self.assertEqual(empty["codes"], set())
        self.assertEqual(prior["run_date"], "20261030")
        self.assertEqual(prior["codes"], {"600002.SH", "600003.SH"})
        self.assertTrue(prior["source"].endswith("hs300-dividend-top10-20261030.csv"))

        member = module.apply_dividend_yield_hysteresis(
            module.dividend_yield_profile(frame), "600002.SH", prior
        )
        newcomer = module.apply_dividend_yield_hysteresis(
            module.dividend_yield_profile(frame), "600005.SH", prior
        )
        no_prior = module.apply_dividend_yield_hysteresis(
            module.dividend_yield_profile(frame), "600002.SH", None
        )

        self.assertTrue(member["long_term_dividend_above_3"])
        self.assertEqual(member["dividend_yield_required_ratio"], 0.75)
        self.assertTrue(member["prior_formal_top10_member"])
        self.assertFalse(newcomer["long_term_dividend_above_3"])
        self.assertEqual(newcomer["dividend_yield_required_ratio"], 0.80)
        self.assertFalse(no_prior["long_term_dividend_above_3"])
        self.assertEqual(no_prior["prior_formal_top10_source"], "")
        below = module.apply_dividend_yield_hysteresis(
            module.dividend_yield_profile(frame.assign(dv_ttm=[None] * 251 + [4.0] * 749)),
            "600002.SH",
            prior,
        )
        self.assertFalse(below["long_term_dividend_above_3"])
        self.assertIn(
            "低于75%（上期正式Top10成员保留线）",
            module.evaluate_market_dividend_preconditions({"current_price": 10, **below}),
        )

    def test_insufficient_dividend_data_fails_before_financial_report(self):
        module = load_module()
        row = {
            "current_price": 10,
            "current_dividend_yield": 4,
            "dividend_yield_valid_days_5y": 999,
            "dividend_yield_observation_days_5y": 999,
            "dividend_yield_data_coverage_5y": 1.0,
            "dividend_yield_data_sufficient": False,
            "dividend_yield_ge3_ratio": 1.0,
            "long_term_dividend_above_3": False,
        }

        reason = module.evaluate_market_dividend_preconditions(row)

        self.assertIn("有效数据不足", reason)
        self.assertIn("1000", reason)

    def test_direct_real_estate_policy_excludes_only_confirmed_main_business(self):
        module = load_module()

        direct = module.real_estate_relevance(
            {"industry": "全国地产", "main_business": "房地产开发与商品房销售"}
        )
        construction = module.real_estate_relevance(
            {"industry": "建筑工程", "main_business": "建筑施工、基建投资及房地产开发"}
        )

        self.assertEqual(direct["real_estate_relevance_score"], 100)
        self.assertTrue(module.is_real_estate_related({**direct}))
        self.assertEqual(construction["real_estate_relevance_score"], 0)
        self.assertFalse(module.is_real_estate_related({**construction}))

    def test_portfolio_scope_gate_uses_structured_business_without_company_quality(self):
        module = load_module()

        passed = module.portfolio_scope_gate_profile(
            {
                "industry": "建筑工程",
                "main_business": "建筑施工、基础设施建设",
                "business_scope": "建筑施工；房地产开发经营",
            }
        )
        failed = module.portfolio_scope_gate_profile(
            {
                "industry": "全国地产",
                "main_business": "房地产开发、销售、租赁及物业管理",
                "business_scope": "房地产开发经营",
            }
        )

        self.assertTrue(passed["portfolio_scope_gate_passed"])
        self.assertNotIn("company_quality", passed)
        self.assertFalse(failed["portfolio_scope_gate_passed"])

    def test_empty_tushare_csv_is_treated_as_missing_data(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp)
            empty_csv = market / "daily_basic_600027.SH_20210728_20260806.csv"
            empty_csv.write_text("\ufeff\n", encoding="utf-8")

            try:
                result = module.read_market_csv(market, "daily_basic", "600027.SH")
            except pd.errors.EmptyDataError:
                self.fail("空的 Tushare CSV 应按缺失数据处理，而不是中断全量筛选")

            self.assertTrue(result.empty)

    def test_skill_contract_describes_hs300_without_a50_scope(self):
        text = SKILL.read_text(encoding="utf-8")

        self.assertIn("name: ahongli", text)
        self.assertIn("沪深300", text)
        self.assertIn("stock_company", text)
        self.assertIn("does not consume subjective `financial-report-reader`", text)
        self.assertNotIn("公司质量", text)
        self.assertNotIn("latest_period", text)
        self.assertNotIn("中证A50", text)
        self.assertNotIn("a50-dividend", text)

    def test_implemented_cash_dividends_use_tax_inclusive_field_and_ignore_stock_only_events(self):
        module = load_module()
        dividends = pd.DataFrame(
            [
                {
                    "end_date": "20241231",
                    "div_proc": "实施",
                    "imp_ann_date": "20250601",
                    "cash_div": 0.08,
                    "cash_div_tax": 0.10,
                    "base_share": 10000,
                },
                {
                    "end_date": "20241231",
                    "div_proc": "实施",
                    "imp_ann_date": "20250602",
                    "cash_div": None,
                    "cash_div_tax": None,
                    "stk_div": 0.5,
                    "base_share": 10000,
                },
            ]
        )

        events = module._implemented_cash_dividend_events(dividends, "20260820")

        self.assertEqual(len(events), 1)
        self.assertEqual(events.iloc[0]["_cash_div_tax"], 0.10)
        self.assertEqual(events.iloc[0]["_cash_dividend_total_yuan"], 10_000_000)

    def test_dividend_history_normalizes_dps_for_stock_dividends_and_does_not_cap_years(self):
        module = load_module()
        rows = []
        for year in range(2006, 2026):
            rows.append(
                {
                    "end_date": f"{year}1231",
                    "div_proc": "实施",
                    "imp_ann_date": f"{year + 1}0601",
                    "cash_div_tax": 1.0 if year < 2025 else 0.5,
                    "base_share": 10000,
                    "stk_div": 1.0 if year == 2024 else 0.0,
                }
            )

        profile = module.dividend_history_profile(pd.DataFrame(rows), "20260820")

        self.assertEqual(profile["dividend_anchor_year"], 2025)
        self.assertEqual(profile["consecutive_dividend_years"], 20)
        self.assertAlmostEqual(profile["annual_comparable_dps"][2024], 0.5)
        self.assertAlmostEqual(profile["annual_comparable_dps"][2025], 0.5)
        self.assertAlmostEqual(profile["latest_dps_to_prior3_median"], 1.0)

    def test_stock_only_implemented_event_adjusts_comparable_dps_without_counting_as_cash(self):
        module = load_module()
        rows = [
            {
                "end_date": "20241231",
                "div_proc": "实施",
                "imp_ann_date": "20250601",
                "cash_div_tax": 1.0,
                "base_share": 10000,
            },
            {
                "end_date": "20241231",
                "div_proc": "实施",
                "imp_ann_date": "20250602",
                "cash_div_tax": None,
                "base_share": 10000,
                "stk_div": 1.0,
            },
            {
                "end_date": "20251231",
                "div_proc": "实施",
                "imp_ann_date": "20260601",
                "cash_div_tax": 0.5,
                "base_share": 20000,
            },
        ]

        profile = module.dividend_history_profile(pd.DataFrame(rows), "20260820")

        self.assertAlmostEqual(profile["annual_comparable_dps"][2024], 0.5)
        self.assertAlmostEqual(profile["annual_comparable_dps"][2025], 0.5)
        self.assertEqual(profile["annual_cash_dividend_total_yuan"][2024], 100_000_000)

    def test_duplicate_implemented_rows_differing_only_by_ann_date_count_once(self):
        # Tushare returns 南京银行 FY2023 实施 twice (ann_date 20240427 and 20240521).
        module = load_module()
        def event(end_date, ann_date, cash, imp, record, base_share=1_034_375.0):
            return {
                "ts_code": "601009.SH", "end_date": end_date, "ann_date": ann_date,
                "div_proc": "实施", "cash_div_tax": cash, "base_share": base_share,
                "record_date": record, "ex_date": record, "pay_date": record, "imp_ann_date": imp,
            }
        rows = [
            event("20211231", "20220507", 0.46, "20220609", "20220616"),
            event("20221231", "20230429", 0.5339, "20230615", "20230620"),
            event("20221231", "20230520", 0.5339, "20230615", "20230620"),
            event("20231231", "20240427", 0.5367, "20240607", "20240613"),
            event("20231231", "20240521", 0.5367, "20240607", "20240613"),
            event("20240630", "20240903", 0.34626, "20241025", "20241031"),
            event("20240630", "20240903", 0.34626, "20241025", "20241031"),
            event("20241231", "20250422", 0.19931, "20250617", "20250620"),
            event("20241231", "20250517", 0.19931, "20250617", "20250620"),
            # Two genuinely distinct interim and final events in one fiscal year still add up.
            event("20250630", "20251028", 0.3062, "20251114", "20251119"),
            event("20251231", "20260516", 0.22295, "20260605", "20260612"),
        ]

        profile = module.dividend_history_profile(pd.DataFrame(rows), "20261101")

        self.assertAlmostEqual(profile["annual_raw_dps"][2023], 0.5367)
        self.assertAlmostEqual(profile["annual_raw_dps"][2024], 0.34626 + 0.19931)
        self.assertAlmostEqual(profile["annual_raw_dps"][2025], 0.3062 + 0.22295)
        self.assertAlmostEqual(profile["annual_cash_dividend_total_yuan"][2023], 0.5367 * 1_034_375.0 * 10_000)
        self.assertGreater(profile["latest_dps_to_prior3_median"], 0.95)

    def test_explicit_no_dividend_does_not_allow_anchor_year_fallback(self):
        module = load_module()
        dividends = pd.DataFrame(
            [
                {
                    "end_date": "20241231",
                    "div_proc": "实施",
                    "imp_ann_date": "20250601",
                    "cash_div_tax": 0.5,
                    "base_share": 10000,
                }
            ]
        )

        profile = module.dividend_history_profile(
            dividends,
            "20260820",
            explicit_no_dividend_years={2025},
        )

        self.assertEqual(profile["dividend_anchor_year"], 2025)
        self.assertEqual(profile["consecutive_dividend_years"], 0)
        self.assertEqual(profile["data_quality"], "normal")

    def test_ttm_roe_uses_annual_plus_current_ytd_minus_prior_ytd(self):
        module = load_module()
        income = pd.DataFrame(
            [
                {"end_date": "20240331", "n_income_attr_p": 20},
                {"end_date": "20241231", "n_income_attr_p": 100},
                {"end_date": "20250331", "n_income_attr_p": 30},
            ]
        )
        balance = pd.DataFrame(
            [
                {"end_date": "20240331", "total_hldr_eqy_exc_min_int": 1000},
                {"end_date": "20250331", "total_hldr_eqy_exc_min_int": 1100},
            ]
        )

        result = module.build_ttm_roe_series(income, balance)
        row = result.loc[result["end_date"].eq("20250331")].iloc[0]

        self.assertEqual(row["ttm_parent_net_profit"], 110)
        self.assertAlmostEqual(row["ttm_roe"], 110 / 1050 * 100)

    def test_droe_compares_same_quarter_ttm_roe(self):
        module = load_module()
        series = pd.DataFrame(
            [
                {"end_date": "20250331", "ttm_roe": 10.0},
                {"end_date": "20260331", "ttm_roe": 12.5},
            ]
        )

        self.assertEqual(module.latest_roe_metrics(series)["droe"], 2.5)

    def test_payout_ratio_gate_uses_three_year_average_and_latest_bounds(self):
        module = load_module()

        passed = module.payout_ratio_gate({2023: 0.20, 2024: 0.30, 2025: 0.40})
        failed = module.payout_ratio_gate({2023: 0.05, 2024: 0.10, 2025: 0.15})

        self.assertTrue(passed["passed"])
        self.assertFalse(failed["passed"])
        self.assertEqual(failed["three_year_average_payout_ratio"], 0.10)

    def test_profit_trend_gate_requires_four_positive_years_and_tolerates_ten_percent_decline(self):
        module = load_module()

        self.assertTrue(module.profit_trend_gate({2022: 100, 2023: 85, 2024: 92, 2025: 105})["passed"])
        self.assertTrue(module.profit_trend_gate({2022: 100, 2023: 120, 2024: 110, 2025: 90})["passed"])
        self.assertFalse(module.profit_trend_gate({2022: 100, 2023: 120, 2024: 110, 2025: 89.99})["passed"])
        self.assertFalse(module.profit_trend_gate({2022: 100, 2023: -1, 2024: 110, 2025: 120})["passed"])
        self.assertFalse(module.profit_trend_gate({2022: 100, 2023: 120, 2024: 110, 2025: 0})["passed"])

    def test_cashflow_dividend_gate_uses_latest_and_three_year_median(self):
        module = load_module()

        passed = module.cashflow_dividend_gate({2023: 1.1, 2024: 0.9, 2025: 1.2})
        failed = module.cashflow_dividend_gate({2023: 1.2, 2024: 1.1, 2025: 0.8})

        self.assertTrue(passed["passed"])
        self.assertFalse(failed["passed"])
        self.assertEqual(failed["latest_cashflow_dividend_coverage"], 0.8)

    def test_audit_opinion_is_a_structured_hard_gate(self):
        module = load_module()

        self.assertTrue(module.audit_opinion_gate("标准无保留意见")["passed"])
        self.assertFalse(module.audit_opinion_gate("保留意见")["passed"])

    def test_weighted_scores_use_separate_financial_and_nonfinancial_weights(self):
        module = load_module()
        perfect = {
            "roe_percentile": 100,
            "droe_percentile": 100,
            "opcfd_percentile": 100,
            "fcf_dividend_coverage_percentile": 100,
            "dividend_yield_cv_percentile": 100,
            "consecutive_dividend_years_percentile": 100,
            "dps_cagr_5y_percentile": 100,
            "price_score": 0,
            "current_yield_score": 0,
            "dividend_financing_score": 0,
        }

        nonfinancial = module.weighted_quality_score({**perfect, "is_financial": False})
        financial = module.weighted_quality_score({**perfect, "is_financial": True})

        self.assertEqual(sum(module.NONFINANCIAL_FACTOR_WEIGHTS.values()), 1.0)
        self.assertEqual(sum(module.FINANCIAL_FACTOR_WEIGHTS.values()), 1.0)
        self.assertEqual(nonfinancial["dividend_score_total"], 100.0)
        self.assertEqual(financial["dividend_score_total"], 100.0)
        self.assertNotIn("price_score", nonfinancial["score_contributions"])
        self.assertNotIn("dividend_financing_score", financial["score_contributions"])

    def test_bank_quality_profile_requires_three_years_and_applies_safety_gates(self):
        module = load_module()
        records = [
            {
                "period": period,
                "npl_ratio": npl,
                "provision_coverage_ratio": provision,
                "loan_provision_ratio": loan_provision,
                "net_interest_margin": nim,
                "cost_income_ratio": cost,
                "core_tier1_capital_ratio": core,
                "tier1_capital_ratio": tier1,
                "capital_adequacy_ratio": capital,
                "data_quality": "normal",
            }
            for period, npl, provision, loan_provision, nim, cost, core, tier1, capital in [
                ("20231231", 1.30, 220, 2.80, 1.40, 30, 10.0, 11.0, 14.0),
                ("20241231", 1.20, 230, 2.85, 1.30, 29, 10.3, 11.2, 14.2),
                ("20251231", 1.10, 240, 2.90, 1.20, 28, 10.6, 11.4, 14.5),
            ]
        ]

        passed = module.bank_quality_profile(records)
        failed = module.bank_quality_profile(
            [*records[:-1], {**records[-1], "npl_ratio": 2.10}]
        )
        failed_loan_provision = module.bank_quality_profile(
            [*records[:-1], {**records[-1], "loan_provision_ratio": 1.49}]
        )
        boundary_loan_provision = module.bank_quality_profile(
            [*records[:-1], {**records[-1], "loan_provision_ratio": 1.50}]
        )

        self.assertTrue(passed["bank_quality_gate_passed"])
        self.assertEqual(passed["bank_npl_ratio"], 1.10)
        self.assertAlmostEqual(passed["bank_npl_change_3y"], -0.20)
        self.assertAlmostEqual(passed["bank_nim_change_3y"], -0.20)
        self.assertAlmostEqual(passed.get("bank_required_loan_provision_ratio"), 1.65)
        self.assertAlmostEqual(passed.get("bank_excess_loan_provision_ratio"), 1.25)
        self.assertTrue(boundary_loan_provision["bank_quality_gate_passed"])
        self.assertFalse(failed["bank_quality_gate_passed"])
        self.assertIn("不良贷款率", failed["bank_quality_gate_reason"])
        self.assertFalse(failed_loan_provision["bank_quality_gate_passed"])
        self.assertIn("贷款拨备率", failed_loan_provision["bank_quality_gate_reason"])
        self.assertIn("低于1.5%", failed_loan_provision["bank_quality_gate_reason"])

    def test_bank_weight_model_is_independent_and_totals_one_hundred(self):
        module = load_module()
        perfect = {
            "is_bank": True,
            "roe_percentile": 100,
            "droe_percentile": 100,
            "bank_npl_quality_percentile": 100,
            "bank_provision_quality_percentile": 100,
            "bank_capital_resilience_percentile": 100,
            "bank_nim_quality_percentile": 100,
            "bank_cost_income_ratio_percentile": 100,
            "dividend_yield_cv_percentile": 100,
            "consecutive_dividend_years_percentile": 100,
            "dps_cagr_5y_percentile": 100,
        }

        score = module.weighted_quality_score(perfect)

        self.assertEqual(sum(module.BANK_FACTOR_WEIGHTS.values()), 1.0)
        self.assertEqual(score["dividend_score_total"], 100.0)

    def test_bank_minimal_rebalance_prioritizes_levels_over_yield_cv_and_trends(self):
        module = load_module()

        self.assertEqual(module.BANK_FACTOR_WEIGHTS["roe"], 0.15)
        self.assertEqual(module.BANK_FACTOR_WEIGHTS["dividend_yield_cv_5y"], 0.10)
        self.assertEqual(sum(module.BANK_FACTOR_WEIGHTS.values()), 1.0)

        frame = pd.DataFrame(
            [
                {
                    "bank_npl_ratio": 0.9,
                    "bank_npl_change_3y": -0.01,
                    "bank_provision_coverage_ratio": 390,
                    "bank_loan_provision_ratio": 3.7,
                    "bank_core_tier1_capital_ratio": 14,
                    "bank_capital_adequacy_ratio": 18,
                    "bank_net_interest_margin": 1.9,
                    "bank_nim_change_3y": -0.30,
                },
                {
                    "bank_npl_ratio": 1.1,
                    "bank_npl_change_3y": -0.10,
                    "bank_provision_coverage_ratio": 360,
                    "bank_loan_provision_ratio": 4.0,
                    "bank_core_tier1_capital_ratio": 12,
                    "bank_capital_adequacy_ratio": 14,
                    "bank_net_interest_margin": 1.6,
                    "bank_nim_change_3y": -0.10,
                },
            ]
        )

        module._build_bank_composite_percentiles(frame)

        self.assertEqual(frame.loc[0, "bank_npl_quality_percentile"], 90.0)
        self.assertEqual(frame.loc[0, "bank_nim_quality_percentile"], 85.0)
        self.assertEqual(frame.loc[0, "bank_provision_quality_percentile"], 100.0)

    def test_bank_cross_section_rewards_asset_quality_capital_and_efficiency(self):
        module = load_module()
        shared = {
            "is_financial": True,
            "is_bank": True,
            "roe": 10,
            "droe": 0,
            "roe_stability_12q": 1.0,
            "dividend_yield_cv_5y": 0.2,
            "consecutive_dividend_years": 10,
            "dps_cagr_5y": 0.05,
        }
        rows = [
            {
                **shared,
                "ts_code": "GOOD",
                "bank_npl_ratio": 0.8,
                "bank_npl_change_3y": -0.2,
                "bank_provision_coverage_ratio": 350,
                "bank_loan_provision_ratio": 3.5,
                "bank_core_tier1_capital_ratio": 13,
                "bank_capital_adequacy_ratio": 17,
                "bank_net_interest_margin": 1.8,
                "bank_nim_change_3y": 0.0,
                "bank_cost_income_ratio": 25,
            },
            {
                **shared,
                "ts_code": "WEAK",
                "bank_npl_ratio": 1.8,
                "bank_npl_change_3y": 0.3,
                "bank_provision_coverage_ratio": 160,
                "bank_loan_provision_ratio": 2.0,
                "bank_core_tier1_capital_ratio": 8,
                "bank_capital_adequacy_ratio": 11,
                "bank_net_interest_margin": 1.0,
                "bank_nim_change_3y": -0.3,
                "bank_cost_income_ratio": 45,
            },
        ]

        scored = {row["ts_code"]: row for row in module.score_cross_section(rows)}

        self.assertGreater(
            scored["GOOD"]["dividend_score_total"],
            scored["WEAK"]["dividend_score_total"],
        )
        self.assertGreater(
            scored["GOOD"]["bank_npl_quality_percentile"],
            scored["WEAK"]["bank_npl_quality_percentile"],
        )

    def test_single_insurer_uses_all_financials_as_percentile_reference(self):
        module = load_module()
        bank = {
            "ts_code": "BANK",
            "is_financial": True,
            "is_bank": True,
            "roe": 20,
            "droe": 2,
            "roe_stability_12q": 1.0,
            "dividend_yield_cv_5y": 0.10,
            "consecutive_dividend_years": 20,
            "dps_cagr_5y": 0.10,
            "bank_npl_ratio": 0.8,
            "bank_npl_change_3y": -0.2,
            "bank_provision_coverage_ratio": 350,
            "bank_loan_provision_ratio": 3.5,
            "bank_core_tier1_capital_ratio": 13,
            "bank_capital_adequacy_ratio": 17,
            "bank_net_interest_margin": 1.8,
            "bank_nim_change_3y": 0.0,
            "bank_cost_income_ratio": 25,
        }
        insurer = {
            "ts_code": "INSURER",
            "is_financial": True,
            "is_bank": False,
            "roe": 10,
            "droe": 1,
            "roe_stability_12q": 1.0,
            "dividend_yield_cv_5y": 0.20,
            "consecutive_dividend_years": 10,
            "dps_cagr_5y": 0.05,
        }

        scored = {row["ts_code"]: row for row in module.score_cross_section([bank, insurer])}

        self.assertLess(scored["INSURER"]["roe_percentile"], 100)
        self.assertLess(scored["INSURER"]["dividend_score_total"], 100)

    def test_cross_section_scoring_reverses_cv_and_keeps_actual_dividend_years(self):
        module = load_module()
        rows = [
            {
                "ts_code": "A",
                "is_financial": False,
                "roe": 10,
                "droe": 1,
                "opcfd": 0.2,
                "fcf_dividend_coverage_3y": 1.2,
                "dividend_yield_cv_5y": 0.10,
                "consecutive_dividend_years": 20,
                "dps_cagr_5y": 0.05,
            },
            {
                "ts_code": "B",
                "is_financial": False,
                "roe": 10,
                "droe": 1,
                "opcfd": 0.2,
                "fcf_dividend_coverage_3y": 1.2,
                "dividend_yield_cv_5y": 0.50,
                "consecutive_dividend_years": 10,
                "dps_cagr_5y": 0.05,
            },
        ]

        scored = module.score_cross_section(rows)
        by_code = {row["ts_code"]: row for row in scored}

        self.assertGreater(by_code["A"]["dividend_yield_cv_percentile"], by_code["B"]["dividend_yield_cv_percentile"])
        self.assertGreater(by_code["A"]["consecutive_dividend_years_percentile"], by_code["B"]["consecutive_dividend_years_percentile"])

    def test_structured_fetch_retries_transient_failures_before_reporting_gap(self):
        module = load_module()
        calls = {"count": 0}

        def flaky(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] < 3:
                raise TimeoutError("Read timed out")
            return {"income": pd.DataFrame()}

        with (
            patch.object(module, "STRUCTURED_FETCH_RETRY_BASE_SECONDS", 0),
            patch.object(module, "fetch_structured_source_frames", side_effect=flaky),
        ):
            frames = module.fetch_structured_source_frames_with_retry(
                None, "600036.SH", "20261101", include_candidate_details=True
            )
        self.assertEqual(calls["count"], 3)
        self.assertIn("income", frames)

        with (
            patch.object(module, "STRUCTURED_FETCH_RETRY_BASE_SECONDS", 0),
            patch.object(module, "fetch_structured_source_frames", side_effect=TimeoutError("down")),
            self.assertRaisesRegex(RuntimeError, "已重试3次"),
        ):
            module.fetch_structured_source_frames_with_retry(
                None, "600036.SH", "20261101", include_candidate_details=False
            )

    def test_dps_growth_uses_log_linear_regression_not_endpoints(self):
        module = load_module()

        self.assertAlmostEqual(module.log_linear_growth_rate([1, 2, 4, 8, 16]), 1.0)
        steady = module.log_linear_growth_rate([1.0, 1.1, 1.21, 1.331, 1.4641])
        self.assertAlmostEqual(steady, 0.10)
        # A low first year inflates endpoint CAGR far more than the regression.
        dip = [0.5, 1.0, 1.0, 1.0, 1.0]
        endpoint = (dip[-1] / dip[0]) ** 0.25 - 1
        self.assertLess(module.log_linear_growth_rate(dip), endpoint)
        self.assertIsNone(module.log_linear_growth_rate([1.0, 0.0, 1.0]))

    def test_interest_bearing_debt_sums_borrowings_bonds_and_current_portion(self):
        module = load_module()
        balance = pd.DataFrame(
            [
                {"end_date": "20251231", "st_borr": 10.0, "lt_borr": 20.0, "bond_payable": None, "non_cur_liab_due_1y": 5.0},
                {"end_date": "20250930", "st_borr": None, "lt_borr": None, "bond_payable": None, "non_cur_liab_due_1y": None},
            ]
        )

        self.assertEqual(module.interest_bearing_debt_at(balance, "20251231"), 35.0)
        self.assertEqual(module.interest_bearing_debt_at(balance, "20250930"), 0.0)
        self.assertIsNone(module.interest_bearing_debt_at(balance, "20250630"))

    def test_opcfd_debt_free_company_ranks_at_top_of_reference_pool(self):
        module = load_module()
        base = {
            "is_financial": False,
            "roe": 10,
            "droe": 0,
            "roe_stability_12q": 1.0,
            "fcf_dividend_coverage_3y": 1.2,
            "dividend_yield_cv_5y": 0.2,
            "consecutive_dividend_years": 10,
            "dps_cagr_5y": 0.05,
        }
        rows = [
            {**base, "ts_code": "FREE", "opcfd": None, "interest_bearing_debt": 0.0, "ttm_cfo_latest": 100.0},
            {**base, "ts_code": "HIGH", "opcfd": 5.0, "interest_bearing_debt": 20.0, "ttm_cfo_latest": 100.0},
            {**base, "ts_code": "LOW", "opcfd": 0.1, "interest_bearing_debt": 1000.0, "ttm_cfo_latest": 100.0},
            {**base, "ts_code": "BURN", "opcfd": None, "interest_bearing_debt": 0.0, "ttm_cfo_latest": -5.0},
        ]

        scored = {row["ts_code"]: row for row in module.score_cross_section(rows)}

        self.assertEqual(scored["FREE"]["opcfd_percentile"], 100.0)
        self.assertEqual(scored["BURN"]["opcfd_percentile"], 25.0)
        self.assertGreater(scored["HIGH"]["opcfd_percentile"], scored["LOW"]["opcfd_percentile"])
        self.assertIsNotNone(scored["FREE"]["dividend_score_total"])
        self.assertNotIn("opcfd_rank_value", scored["FREE"])

    def test_droe_is_standardized_by_own_roe_volatility(self):
        module = load_module()
        base = {
            "is_financial": True,
            "is_bank": False,
            "roe": 10,
            "dividend_yield_cv_5y": 0.2,
            "consecutive_dividend_years": 10,
            "dps_cagr_5y": 0.05,
        }
        rows = [
            {**base, "ts_code": "VOLATILE", "droe": 3.0, "roe_stability_12q": 6.0},
            {**base, "ts_code": "STEADY", "droe": 1.0, "roe_stability_12q": 0.5},
            {**base, "ts_code": "FLAT", "droe": 0.0, "roe_stability_12q": 0.0},
        ]

        scored = {row["ts_code"]: row for row in module.score_cross_section(rows)}

        self.assertAlmostEqual(scored["VOLATILE"]["droe_standardized"], 0.5)
        self.assertAlmostEqual(scored["STEADY"]["droe_standardized"], 2.0)
        self.assertEqual(scored["FLAT"]["droe_standardized"], 0.0)
        self.assertGreater(scored["STEADY"]["droe_percentile"], scored["VOLATILE"]["droe_percentile"])

    def test_ranking_ties_differences_below_disclosure_precision_without_winsorizing(self):
        module = load_module()
        base = {
            "is_financial": True,
            "is_bank": False,
            "droe": 0,
            "roe_stability_12q": 1.0,
            "dividend_yield_cv_5y": 0.2,
            "consecutive_dividend_years": 10,
        }
        rows = [
            {**base, "ts_code": "A", "roe": 10.01, "dps_cagr_5y": 0.051},
            {**base, "ts_code": "B", "roe": 10.04, "dps_cagr_5y": 0.049},
            {**base, "ts_code": "C", "roe": 10.20, "dps_cagr_5y": 0.080},
            {**base, "ts_code": "D", "roe": 50.00, "dps_cagr_5y": 0.020},
        ]

        scored = {row["ts_code"]: row for row in module.score_cross_section(rows)}

        self.assertEqual(scored["A"]["roe_percentile"], scored["B"]["roe_percentile"])
        self.assertLess(scored["B"]["roe_percentile"], scored["C"]["roe_percentile"])
        self.assertEqual(scored["D"]["roe_percentile"], 100.0)
        self.assertEqual(scored["A"]["dps_cagr_5y_percentile"], scored["B"]["dps_cagr_5y_percentile"])
        self.assertEqual(module.precision_bucket(pd.Series([0.124, 0.126]), 0.05).round(2).tolist(), [0.1, 0.15])

    def test_new_contract_uses_top10_and_excludes_legacy_score_fields(self):
        module = load_module()
        text = SKILL.read_text(encoding="utf-8")

        self.assertEqual(module.TOP_CANDIDATE_COUNT, 10)
        for field in [
            "price_score",
            "current_yield_score",
            "dividend_safety_score",
            "dividend_financing_score",
            "cash_dividend_execution_score",
            "company_quality_score",
            "company_quality",
            "company_quality_gate_passed",
            "latest_period",
            "analysis_latest_period",
            "financial_report_period_match",
        ]:
            self.assertNotIn(field, module.CSV_FIELDS)
        self.assertIn("Top10", text)
        self.assertNotIn("分红融资比：7 分", text)

    def test_statement_deduplication_uses_consolidated_latest_revision_available_by_run_date(self):
        module = load_module()
        frame = pd.DataFrame(
            [
                {"end_date": "20251231", "report_type": "1", "f_ann_date": "20260301", "update_flag": "0", "value": 10},
                {"end_date": "20251231", "report_type": "1", "f_ann_date": "20260320", "update_flag": "1", "value": 12},
                {"end_date": "20251231", "report_type": "2", "f_ann_date": "20260325", "update_flag": "1", "value": 99},
                {"end_date": "20251231", "report_type": "1", "f_ann_date": "20260821", "update_flag": "1", "value": 15},
            ]
        )

        result = module.dedupe_statement_rows(frame, "20260820")

        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["value"], 12)

    def test_structured_gate_profile_is_complete_before_report_quality(self):
        module = load_module()
        passed = module.structured_gate_profile(
            {
                "market_preflight_passed": True,
                "is_financial": False,
                "three_year_continuous_dividend_passed": True,
                "payout_ratio_gate_passed": True,
                "roe_stability_gate_passed": True,
                "profit_trend_gate_passed": True,
                "latest_dps_to_prior3_median": 0.8,
                "cashflow_dividend_gate_passed": True,
                "audit_gate_passed": True,
                "structured_data_quality": "normal",
                "industry": "电力",
            }
        )
        failed = module.structured_gate_profile(
            {
                "market_preflight_passed": True,
                "is_financial": False,
                "three_year_continuous_dividend_passed": True,
                "payout_ratio_gate_passed": True,
                "roe_stability_gate_passed": True,
                "profit_trend_gate_passed": True,
                "latest_dps_to_prior3_median": 0.6,
                "cashflow_dividend_gate_passed": True,
                "audit_gate_passed": True,
                "structured_data_quality": "normal",
                "industry": "电力",
            }
        )

        self.assertTrue(passed["structured_gate_passed"])
        self.assertNotIn("company_quality", passed)
        self.assertFalse(failed["structured_gate_passed"])
        self.assertIn("削减", failed["structured_gate_reason"])

    def test_top10_contains_only_selected_rows(self):
        module = load_module()
        rows = [
            {"ts_code": "A", "selected": "是", "dividend_score_total": 80},
            {"ts_code": "B", "selected": "否", "dividend_score_total": 99},
            {"ts_code": "C", "selected": "是", "dividend_score_total": 90},
        ]

        top = module.formal_top_candidates(rows)

        self.assertEqual([row["ts_code"] for row in top], ["C", "A"])

    def test_top10_caps_every_industry_at_three(self):
        module = load_module()
        rows = [
            {"ts_code": f"B{index}", "industry": "银行", "selected": "是", "dividend_score_total": 100 - index}
            for index in range(7)
        ] + [
            {"ts_code": f"P{index}", "industry": "电力", "selected": "是", "dividend_score_total": 50 - index}
            for index in range(6)
        ] + [
            {"ts_code": f"O{index}", "industry": "食品", "selected": "是", "dividend_score_total": 30 - index}
            for index in range(4)
        ] + [
            {"ts_code": "T0", "industry": "电信", "selected": "是", "dividend_score_total": 20},
        ]

        top = module.formal_top_candidates(rows)

        self.assertEqual(
            [row["ts_code"] for row in top],
            ["B0", "B1", "B2", "P0", "P1", "P2", "O0", "O1", "O2", "T0"],
        )

    def test_candidate_rows_mark_industry_capped_rows_and_keep_score_rank(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp)
            constituents = [
                {"ts_code": f"60000{index}.SH", "name": f"银{index}", "industry": "银行"}
                for index in range(8)
            ] + [{"ts_code": "600100.SH", "name": "电", "industry": "电力"}]
            pd.DataFrame(constituents).to_csv(market / "constituents.csv", index=False)
            structured = {
                item["ts_code"]: {
                    "ts_code": item["ts_code"],
                    "market_preflight_passed": True,
                    "structured_gate_passed": True,
                }
                for item in constituents
            }
            scores = {item["ts_code"]: 90 - index for index, item in enumerate(constituents)}

            def fake_score(rows, factor_weights=None):
                return [{**row, "dividend_score_total": scores[row["ts_code"]]} for row in rows]

            with (
                patch.object(module, "evaluate_market_dividend_preconditions", return_value=None),
                patch.object(module, "score_cross_section", side_effect=fake_score),
            ):
                rows = module.build_candidate_rows(market, structured_factors=structured)

        by_code = {row["ts_code"]: row for row in rows}
        capped = by_code["600003.SH"]
        self.assertEqual(capped["selection_status"], "concentration_capped")
        self.assertEqual(capped["selected"], "否")
        self.assertIn("行业上限", capped["selected_reason"])
        self.assertIn("银行已有3家", capped["selected_reason"])
        self.assertEqual(capped["rank"], 4)
        self.assertEqual(capped["top10_rank"], "")
        self.assertEqual(by_code["600100.SH"]["rank"], 9)
        # The promoted company takes the next Top10 position; rank stays full-universe.
        self.assertEqual(by_code["600100.SH"]["top10_rank"], 4)
        self.assertEqual(by_code["600002.SH"]["top10_rank"], 3)
        self.assertEqual(
            [row["ts_code"] for row in module.formal_top_candidates(rows)],
            [*(f"60000{index}.SH" for index in range(3)), "600100.SH"],
        )

    def test_structured_factor_record_calculates_all_nonfinancial_gates_and_scores(self):
        module = load_module()
        periods = []
        for year in range(2022, 2026):
            periods.extend(
                [
                    (f"{year}0331", 25_000_000),
                    (f"{year}0630", 50_000_000),
                    (f"{year}0930", 75_000_000),
                    (f"{year}1231", 100_000_000),
                ]
            )
        periods.append(("20260331", 25_000_000))
        income = pd.DataFrame(
            [{"end_date": period, "n_income_attr_p": value} for period, value in periods]
        )
        balance = pd.DataFrame(
            [
                {
                    "end_date": period,
                    "total_hldr_eqy_exc_min_int": 1_000_000_000,
                    "total_liab": 500_000_000,
                    "st_borr": 100_000_000,
                    "lt_borr": 150_000_000,
                    "bond_payable": None,
                    "non_cur_liab_due_1y": 50_000_000,
                }
                for period, _ in periods
            ]
        )
        cashflow = pd.DataFrame(
            [
                {
                    "end_date": period,
                    "n_cashflow_act": value * 1.5,
                    "c_pay_acq_const_fiolta": 20_000_000 if period.endswith("1231") else 5_000_000,
                }
                for period, value in periods
            ]
        )
        fina = pd.DataFrame(
            [
                {"end_date": f"{year}1231", "profit_dedt": 100_000_000}
                for year in range(2022, 2026)
            ]
        )
        dividends = pd.DataFrame(
            [
                {
                    "end_date": f"{year}1231",
                    "div_proc": "实施",
                    "imp_ann_date": f"{year + 1}0601",
                    "cash_div_tax": 0.30,
                    "base_share": 10000,
                }
                for year in range(2021, 2026)
            ]
        )
        audit = pd.DataFrame(
            [{"end_date": "20251231", "ann_date": "20260320", "audit_result": "标准无保留意见"}]
        )

        record = module.structured_factor_record_from_frames(
            ts_code="600001.SH",
            industry="电力",
            run_date="20260820",
            dividends=dividends,
            income=income,
            fina_indicator=fina,
            cashflow=cashflow,
            balance=balance,
            audit=audit,
            market_preflight_passed=True,
            roe_stability_cutoff=1.0,
        )

        self.assertFalse(record["is_financial"])
        self.assertEqual(record["dividend_anchor_year"], 2025)
        self.assertAlmostEqual(record["three_year_average_payout_ratio"], 0.30)
        self.assertTrue(record["payout_ratio_gate_passed"])
        self.assertEqual(record["roe_stability_observations"], 12)
        self.assertTrue(record["roe_stability_gate_passed"])
        self.assertTrue(record["profit_trend_gate_passed"])
        self.assertTrue(record["cashflow_dividend_gate_passed"])
        self.assertTrue(record["audit_gate_passed"])
        self.assertGreater(record["opcfd"], 0)
        self.assertGreater(record["fcf_dividend_coverage_3y"], 1)
        self.assertTrue(record["structured_gate_passed"])
        self.assertAlmostEqual(json.loads(record["annual_payout_ratios_json"])["2025"], 0.30)
        self.assertEqual(len(json.loads(record["ttm_roe_12q_json"])), 12)
        self.assertEqual(record["structured_as_of_date"], "20260820")

    def test_structured_source_fetch_is_light_for_market_failures(self):
        module = load_module()

        class FakePro:
            def __init__(self):
                self.calls = []

            def _record(self, name):
                self.calls.append(name)
                return pd.DataFrame()

            def income(self, **kwargs):
                return self._record("income")

            def balancesheet(self, **kwargs):
                return self._record("balancesheet")

            def dividend(self, **kwargs):
                return self._record("dividend")

            def fina_indicator(self, **kwargs):
                return self._record("fina_indicator")

            def cashflow(self, **kwargs):
                return self._record("cashflow")

            def fina_audit(self, **kwargs):
                return self._record("fina_audit")

        light = FakePro()
        module.fetch_structured_source_frames(
            light,
            "600001.SH",
            "20260820",
            include_candidate_details=False,
        )
        full = FakePro()
        module.fetch_structured_source_frames(
            full,
            "600001.SH",
            "20260820",
            include_candidate_details=True,
        )

        self.assertEqual(light.calls, ["income", "balancesheet"])
        # fina_indicator reaches back PROFIT_HISTORY_YEARS in four-year windows
        # (2014–2017, 2018–2021, 2022–2025, 2026); the last income call fetches
        # EBIT and interest expense for the v2 debt-service gate.
        self.assertEqual(
            full.calls,
            ["income", "balancesheet", "dividend"] + ["fina_indicator"] * 4 + ["cashflow", "fina_audit", "income"],
        )

    def test_structured_factor_cache_must_cover_the_full_constituent_snapshot(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp)
            pd.DataFrame(
                [
                    {"ts_code": "600001.SH", "name": "甲", "industry": "电力"},
                    {"ts_code": "600002.SH", "name": "乙", "industry": "银行"},
                ]
            ).to_csv(market / "constituents.csv", index=False)
            pd.DataFrame(
                [
                    {"ts_code": "600001.SH", "structured_gate_passed": True},
                    {"ts_code": "600002.SH", "structured_gate_passed": False},
                ]
            ).to_csv(market / module.STRUCTURED_FACTORS_FILENAME, index=False)

            cached = module.ensure_structured_factor_data(
                "20260820",
                market,
                skip_fetch=True,
                rule_version="v1",
            )
            self.assertEqual(set(cached), {"600001.SH", "600002.SH"})
            # A cache without v2 factors cannot serve a v2 run.
            with self.assertRaises(RuntimeError):
                module.ensure_structured_factor_data("20260820", market, skip_fetch=True, rule_version="v2")

            pd.DataFrame(
                [{"ts_code": "600001.SH", "structured_gate_passed": True}]
            ).to_csv(market / module.STRUCTURED_FACTORS_FILENAME, index=False)
            with self.assertRaises(RuntimeError):
                module.ensure_structured_factor_data("20260820", market, skip_fetch=True)

    def test_skip_fetch_requires_complete_company_profile_cache(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp, patch.object(module, "output_dir", return_value=Path(tmp)):
            market = Path(tmp) / "market_data"
            market.mkdir()
            pd.DataFrame(
                [{"ts_code": "600001.SH", "name": "甲", "main_business": ""}]
            ).to_csv(market / "constituents.csv", index=False)

            with self.assertRaises(RuntimeError):
                module.ensure_market_data("20260820", skip_fetch=True)

    def test_run_strategy_uses_structured_profiles_without_financial_reports(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            market = root / "market_data"
            market.mkdir()
            pd.DataFrame(
                [
                    {"ts_code": "600001.SH", "name": "甲", "industry": "电力"},
                    {"ts_code": "600002.SH", "name": "乙", "industry": "银行"},
                ]
            ).to_csv(market / "constituents.csv", index=False)
            structured = {
                "600001.SH": {"ts_code": "600001.SH", "industry": "电力", "is_bank": False, "market_preflight_passed": True, "structured_gate_passed": True},
                "600002.SH": {"ts_code": "600002.SH", "industry": "银行", "is_bank": True, "market_preflight_passed": True, "structured_gate_passed": False},
            }
            rows = [
                {"ts_code": "600001.SH", "selected": "是", "dividend_score_total": 90},
                {"ts_code": "600002.SH", "selected": "否", "dividend_score_total": 99},
            ]
            observed = {"csv": [], "stage_counts": None}
            bank_profiles = {
                "600002.SH": {
                    "ts_code": "600002.SH",
                    "is_bank": True,
                    "bank_quality_data_quality": "normal",
                    "bank_quality_gate_passed": True,
                }
            }

            def fake_write_csv(content, path, **kwargs):
                observed["csv"].append((path.name, [row["ts_code"] for row in content]))

            def fake_write_markdown(*args, **kwargs):
                observed["stage_counts"] = kwargs["stage_counts"]

            with (
                patch.object(module, "output_dir", return_value=root),
                patch.object(module, "ensure_market_data", return_value=market),
                patch.object(module, "ensure_structured_factor_data", return_value=structured),
                patch.object(module, "load_bank_quality_profiles", return_value=bank_profiles) as load_banks,
                patch.object(module, "build_candidate_rows", return_value=rows),
                patch.object(module, "write_csv", side_effect=fake_write_csv),
                patch.object(module, "write_markdown", side_effect=fake_write_markdown),
                patch.object(module, "write_html"),
            ):
                module.run_strategy("20260820", skip_fetch=True)

        self.assertIn(("hs300-dividend-top10-20260820.csv", ["600001.SH"]), observed["csv"])
        self.assertFalse(any("top5" in name for name, _ in observed["csv"]))
        self.assertEqual(observed["stage_counts"]["structured_passers"], 1)
        self.assertNotIn("reused_reports", observed["stage_counts"])
        self.assertNotIn("generated_reports", observed["stage_counts"])
        load_banks.assert_called_once_with(
            market / module.BANK_METRICS_FILENAME,
            {"600002.SH"},
        )

    def test_bank_quality_gate_is_merged_before_cross_section_scoring(self):
        module = load_module()
        structured = {
            "ts_code": "600002.SH",
            "industry": "银行",
            "is_financial": True,
            "is_bank": True,
            "structured_gate_passed": True,
            "structured_gate_status": "passed",
            "structured_gate_reason": "通过通用门槛",
        }
        bank = {
            "ts_code": "600002.SH",
            "is_bank": True,
            "bank_quality_data_quality": "normal",
            "bank_quality_gate_passed": False,
            "bank_quality_gate_reason": "拨备覆盖率低于150%",
        }

        merged = module.merge_bank_quality_gate(structured, bank)

        self.assertFalse(merged["structured_gate_passed"])
        self.assertEqual(merged["structured_gate_status"], "hard_gate_failed")
        self.assertIn("拨备覆盖率", merged["structured_gate_reason"])

    def test_missing_bank_cache_is_prepared_automatically(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / module.BANK_METRICS_FILENAME
            observed = {}

            def prepare_cache(*, output_path, bank_codes, as_of_date):
                observed.update(
                    output_path=output_path,
                    bank_codes=bank_codes,
                    as_of_date=as_of_date,
                )
                rows = []
                for period in ["20231231", "20241231", "20251231"]:
                    rows.append(
                        {
                            "ts_code": "600001.SH",
                            "period": period,
                            "npl_ratio": 1.0,
                            "provision_coverage_ratio": 250,
                            "loan_provision_ratio": 2.6,
                            "net_interest_margin": 1.5,
                            "cost_income_ratio": 30,
                            "core_tier1_capital_ratio": 10,
                            "tier1_capital_ratio": 11,
                            "capital_adequacy_ratio": 14,
                            "data_quality": "normal",
                        }
                    )
                pd.DataFrame(rows).to_csv(output_path, index=False)

            ensure = getattr(module, "ensure_bank_quality_profiles", None)
            self.assertTrue(callable(ensure))
            profiles = ensure(
                path,
                {"600001.SH"},
                "20260831",
                preparer=prepare_cache,
            )

        self.assertEqual(set(profiles), {"600001.SH"})
        self.assertEqual(observed["bank_codes"], {"600001.SH"})
        self.assertEqual(observed["as_of_date"], "20260831")

    def test_markdown_and_html_describe_only_the_new_quality_dividend_model(self):
        module = load_module()
        rows = [
            {
                "rank": 1,
                "ts_code": "600001.SH",
                "name": "甲公司",
                "industry": "电力",
                "selected": "是",
                "selected_reason": "通过全部硬门槛",
                "dividend_score_total": 88,
                "main_business": "发电业务",
                "roe": 12,
                "droe": 1,
                "opcfd": 0.2,
                "fcf_dividend_coverage_3y": 2,
                "dividend_yield_cv_5y": 0.2,
                "consecutive_dividend_years": 15,
                "dps_cagr_5y": 0.05,
            }
        ]
        counts = {
            "universe": 300,
            "market_passers": 44,
            "structured_passers": 20,
            "selected": 10,
        }
        with tempfile.TemporaryDirectory() as tmp:
            markdown = Path(tmp) / "report.md"
            html = Path(tmp) / "report.html"
            module.write_markdown(rows, "20260820", markdown, stage_counts=counts)
            module.write_html(rows, "20260820", html, stage_counts=counts)
            combined = markdown.read_text(encoding="utf-8") + html.read_text(encoding="utf-8")

        self.assertIn("Top10", combined)
        self.assertIn("结构化门槛通过", combined)
        self.assertIn("连续分红年数", combined)
        for obsolete in ["分红融资比", "兑现度", "当前价5", "Top5", "公司质量", "财报"]:
            self.assertNotIn(obsolete, combined)


class FormalRuleV2Test(unittest.TestCase):
    def cyclical_record(self):
        return {
            "ts_code": "600001.SH",
            "name": "甲",
            "industry": "煤炭开采",
            "is_financial": False,
            "is_bank": False,
            "market_preflight_passed": True,
            "dividend_anchor_year": 2025,
            "consecutive_dividend_years": 12,
            "annual_comparable_dps_json": json.dumps({str(year): 1.0 for year in range(2014, 2026)}),
            "annual_profit_dedt_json": json.dumps({str(year): 10.0 for year in range(2016, 2025)} | {"2025": 25.0}),
            "structured_gate_passed": True,
            "structured_gate_status": "passed",
            "structured_gate_reason": "通过",
        }

    def fina(self):
        return pd.DataFrame([{"ts_code": "600001.SH", "end_date": "20251231", "ebit_to_interest": 9.0, "netdebt": 1.0}])

    def test_default_rule_is_v2_with_nonfinancial_cycle_gate(self):
        module = load_module()

        self.assertEqual(module.DEFAULT_RULE_VERSION, "v2")
        self.assertEqual(module.build_argument_parser().parse_args([]).rule_version, "v2")
        params = module.formal_rule_params("v2")
        self.assertEqual(params["cycle_gate_max_ratio"], 2.0)
        self.assertEqual(params["cycle_gate_nonfinancial_only"], 1.0)
        self.assertEqual(module.formal_rule_params("v1"), {})

    def test_apply_rule_version_excludes_cycle_peak_and_tags_records(self):
        module = load_module()
        details = {"600001.SH": {"fina_indicator": self.fina(), "income_interest": pd.DataFrame()}}

        v2 = module.apply_rule_version([self.cyclical_record()], details, "v2", module.formal_rule_params("v2"))[0]
        v1 = module.apply_rule_version([self.cyclical_record()], details, "v1", {})[0]

        self.assertFalse(v2["structured_gate_passed"])
        self.assertEqual(v2["cycle_gate_status"], "hard_gate_failed")
        self.assertEqual(v2["rule_version"], "v2")
        self.assertTrue(v1["structured_gate_passed"])
        self.assertEqual(v1["rule_version"], "v1")

    def test_skip_fetch_accepts_cache_built_with_same_v2_params(self):
        module = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp)
            pd.DataFrame([{"ts_code": "600001.SH", "name": "甲", "industry": "电力"}]).to_csv(market / "constituents.csv", index=False)
            params_json = json.dumps(module.formal_rule_params("v2"), sort_keys=True)
            pd.DataFrame(
                [{"ts_code": "600001.SH", "structured_gate_passed": True, "rule_version": "v2", "rule_params_json": params_json}]
            ).to_csv(market / module.STRUCTURED_FACTORS_FILENAME, index=False)

            cached = module.ensure_structured_factor_data("20260820", market, skip_fetch=True)

        self.assertEqual(set(cached), {"600001.SH"})

    def test_v2_report_lists_gate_exclusions_and_v2_columns(self):
        module = load_module()
        top = {
            "rank": 1, "ts_code": "600002.SH", "name": "乙公司", "industry": "电力", "selected": "是",
            "market_preflight_passed": True, "structured_gate_passed": True, "dividend_score_total": 80,
            "record_score": 70, "quality_score": 90, "dps_cut_count_10y": 0, "profit_dedt_to_10y_median": 1.1,
        }
        excluded = {
            "ts_code": "600001.SH", "name": "甲公司", "industry": "煤炭开采", "selected": "否",
            "market_preflight_passed": True, "structured_gate_passed": False,
            "structured_gate_reason": "最新扣非利润为10年中位数的2.50倍，超过2倍（疑似周期高点）",
        }
        with tempfile.TemporaryDirectory() as tmp:
            markdown = Path(tmp) / "report.md"
            html = Path(tmp) / "report.html"
            module.write_markdown([top, excluded], "20261102", markdown, rule_version="v2")
            module.write_html([top, excluded], "20261102", html, rule_version="v2")
            report = markdown.read_text(encoding="utf-8")
            dashboard = html.read_text(encoding="utf-8")

        self.assertIn("评分规则：v2", report)
        self.assertIn("10年DPS削减次数", report)
        self.assertIn("| 甲公司 | 600001.SH | 煤炭开采 | 最新扣非利润为10年中位数的2.50倍", report)
        self.assertNotIn("OPCFD", report)
        self.assertIn("分红记录分", dashboard)
        self.assertNotIn("OPCFD", dashboard)


if __name__ == "__main__":
    unittest.main()
