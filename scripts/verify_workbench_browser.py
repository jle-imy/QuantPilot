"""Exercise the installed local research UI with Playwright and a disposable preferences store."""

import argparse
import os
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import Browser, Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EARLY = "2026-04-30T16:00:00+08:00"
LATE = "2026-04-30T17:00:00+08:00"
CODES = "000005.SZ，000001.SZ，000004.SZ，600519.SH"


@contextmanager
def server(preferences: Path, *, offline_tushare: bool = False) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    opener = build_opener(ProxyHandler({}))
    python = str(ROOT / ".venv" / "Scripts" / "python.exe")
    command = [python, "-m", "quantpilot.ui.launcher", "--port", str(port)]
    env = {
        **os.environ,
        "QUANTPILOT_WATCHLIST_DIR": str(preferences),
        "QUANTPILOT_PROJECT_ROOT": str(preferences),
    }
    # Run the production UI directly so no test unlocks the user's saved DPAPI credential.
    env.pop("TUSHARE_TOKEN", None)
    if offline_tushare:
        command = [
            python,
            "-m",
            "streamlit",
            "run",
            str(ROOT / "tests" / "fixtures" / "tushare_daily" / "browser_app.py"),
            "--server.address=127.0.0.1",
            f"--server.port={port}",
            "--server.headless=true",
            "--server.fileWatcherType=none",
            "--browser.gatherUsageStats=false",
        ]
        env["TUSHARE_TOKEN"] = "offline-browser-fixture"
    proc = subprocess.Popen(command, cwd=ROOT, env=env)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                with opener.open(url + "/_stcore/health", timeout=1) as response:
                    if response.read() == b"ok":
                        break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("The isolated local Streamlit server did not become ready")
        yield url
    finally:
        if proc.poll() is None:
            # Stop the isolated launcher and any Streamlit child it started.
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        proc.wait(timeout=10)


@contextmanager
def session(browser: Browser, url: str, *, watchlist: bool = True) -> Iterator[Page]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    ctx.route(
        "**/*",
        lambda r: r.continue_() if urlsplit(r.request.url).hostname == "127.0.0.1" else r.abort(),
    )
    page = ctx.new_page()
    page.set_default_timeout(12000)
    try:
        page.goto(url)
        if watchlist:
            page.get_by_text("自选股筛选", exact=True).click()
            expect(page.get_by_role("button", name="000005.SZ")).to_be_visible()
        yield page
    finally:
        ctx.close()


def edit(page: Page, label: str, value: str) -> None:
    field = page.get_by_role("textbox", name=label, exact=True)
    field.fill(value)
    page.get_by_role("heading", name="自选股筛选", exact=True).click()


def save_image(page: Page, directory: Path | None, name: str) -> None:
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
        page.get_by_role("heading", level=1).first.scroll_into_view_if_needed()
        page.screenshot(path=directory / f"personal-{name}-synthetic.png", animations="disabled")


def traces(page: Page, last: str, close: int) -> list[dict[str, object]]:
    page.wait_for_function(
        """([day, price]) => {
        const p = document.querySelector('.js-plotly-plot')?.data?.find(t=>t.type==='candlestick');
        return p?.x?.at(-1) === day && p.close.at(-1) === price;
    }""",
        arg=[last, close],
    )
    return page.locator(".js-plotly-plot").first.evaluate(
        "el => el.data.map(t=>({type:t.type, x:t.x, values:t.close ?? t.y}))"
    )


def run(browser: Browser, preferences: Path, images: Path | None) -> None:
    with server(preferences) as url, session(browser, url) as page:
        edit(page, "自选代码", CODES + ",000005,bad")
        expect(page.get_by_text("非法代码", exact=False).first).to_be_visible()
        edit(page, "自选代码", CODES + ",000005")
        expect(page.get_by_text("已合并 1 个重复代码", exact=False)).to_be_visible()
        expect(page.get_by_text("未加载：600519.SH", exact=False)).to_be_visible()
        page.get_by_text("保存到本机", exact=True).click()
        edit(page, "自选池名称", "盘后复验")
        page.get_by_role("button", name="保存自选池").click()
        expect(page.get_by_text("已保存自选池", exact=False)).to_be_visible()
    print("Saved list; closed the browser session and the server.", flush=True)

    with server(preferences) as url, session(browser, url) as page:
        page.get_by_role("button", name="载入名单和参数").click()
        expect(page.get_by_role("textbox", name="自选代码")).to_have_value(CODES)
        expect(page.get_by_text("有效代码 4 只", exact=False)).to_be_visible()
        save_image(page, images, "list")
        page.get_by_role("radiogroup", name="查看状态").get_by_text("不可判断", exact=True).click()
        page.get_by_role("button", name="000005.SZ").click()
        early = traces(page, "2026-04-28", 10)
        assert len(early[0]["x"]) == 20
        edit(page, "截止时点（含时区）", LATE)
        late = traces(page, "2026-04-30", 12)
        assert len(late[0]["x"]) == 21
        assert next(t for t in late if t["type"] == "scatter")["values"][-1] == 10.1
        page.get_by_role("tab", name="变动比较").click()
        page.get_by_text("比较两个截止时点", exact=True).click()
        expect(page.get_by_text("新到日线 1 条", exact=False)).to_be_visible()
        expect(page.get_by_text("两项条件的判定均变化", exact=False)).to_be_visible()
        page.get_by_text("比较两个成交额门槛", exact=True).click()
        expect(page.get_by_text("退出入选 2 只", exact=False)).to_be_visible()
        page.get_by_role("tab", name="公司研究").click()
        expect(page.get_by_text("缺少上年同期财报", exact=False)).to_be_visible()
        page.get_by_role("tab", name="行情与依据").click()
        edit(page, "20 期成交额中位数门槛（人民币元）", "1001")
        expect(page.get_by_text("中位数低 1 元", exact=False).first).to_be_visible()
        assert traces(page, "2026-04-30", 12) == late
        edit(page, "20 期成交额中位数门槛（人民币元）", "1000")
        edit(page, "截止时点（含时区）", EARLY)
        assert traces(page, "2026-04-28", 10) == early
        page.get_by_role("button", name="返回名单").click()
        expect(page.get_by_role("radio", name="不可判断", exact=True)).to_be_checked()
        page.get_by_role("button", name="000004.SZ").click()
        expect(page.get_by_text("19/20", exact=False).first).to_be_visible()
        edit(page, "自选代码", "000001.SZ")
        expect(page.get_by_role("heading", name="000001.SZ")).to_be_visible()
        assert len(traces(page, "2026-04-30", 12)[0]["x"]) == 21
        page.get_by_role("tab", name="公司研究").click()
        expect(page.get_by_text("20.0%", exact=False).first).to_be_visible()
        expect(page.get_by_text("15 倍", exact=False).first).to_be_visible()
        expect(page.get_by_text("合成经营进展公告", exact=False)).to_have_count(0)
        edit(page, "截止时点（含时区）", "2026-04-30T15:59:59+08:00")
        expect(page.get_by_text("缺少上年同期财报", exact=False).first).to_be_visible()
        expect(page.get_by_text("20.0%", exact=False)).to_have_count(0)
        edit(page, "截止时点（含时区）", LATE)
        expect(page.get_by_text("合成经营进展公告", exact=False).first).to_be_visible()
        save_image(page, images, "company")
        print(
            "Checked restored filter, delayed bar, threshold, chart replay and disclosures.",
            flush=True,
        )

        page.get_by_role("radiogroup", name="研究台功能").get_by_text(
            "筛选复盘", exact=True
        ).click()
        expect(page.get_by_role("heading", name="筛选复盘", exact=True)).to_be_visible()
        expect(page.locator(".js-plotly-plot").first).to_be_visible()
        save_image(page, images, "review")
        page.get_by_text("筛选窗口和价格端点快照", exact=True).click()
        expect(page.get_by_text("report_as_of", exact=False).last).to_be_visible()
        decision = page.get_by_role("combobox", name="决策场次")
        decision.press("ArrowDown")
        decision.fill("2026-04-02")
        page.get_by_role("option").filter(has_text="2026-04-02").click()
        expect(page.get_by_text("观察区间 2026-04-03 开盘至 2026-04-09 收盘。")).to_be_visible()
        expect(page.get_by_text("未成熟", exact=False).filter(visible=True).last).to_be_visible()
        page.get_by_role("radiogroup", name="研究台功能").get_by_text(
            "自选股筛选", exact=True
        ).click()
        expect(page.get_by_role("textbox", name="自选代码")).to_have_value("000001.SZ")
        page.get_by_role("combobox", name="合成日线样本").press("ArrowDown")
        page.get_by_role("option", name="AKShare 格式样本").click()
        edit(page, "自选代码", "600000.SH")
        page.get_by_role("tab", name="行情与依据").click()
        traces(page, "2026-04-30", 8)
        page.get_by_role("tab", name="变动比较").click()
        switch = page.get_by_role("checkbox", name="比较两个截止时点")
        if not switch.is_checked():
            page.get_by_text("比较两个截止时点", exact=True).click()
        expect(page.get_by_text("已有日线修订 1 条", exact=False)).to_be_visible()
        print("Checked pending review and AKShare-format revision in the real browser.", flush=True)


def run_csv(browser: Browser, preferences: Path, images: Path | None) -> None:
    sample = (ROOT / "src" / "quantpilot" / "ui" / "601398-synthetic.csv").read_bytes()
    with server(preferences) as url, session(browser, url, watchlist=False) as page:
        page.get_by_text("日线 CSV", exact=True).click()
        expect(page.get_by_text("尚未导入行情", exact=True)).to_be_visible()
        code = page.get_by_role("textbox", name="股票代码")
        code.fill("601398")
        code.press("Enter")
        uploader = page.locator('input[type="file"]')
        submit = page.get_by_role("button", name="导入并筛选")

        def upload(data: bytes, name: str) -> None:
            uploader.set_input_files({"name": name, "mimeType": "text/csv", "buffer": data})
            expect(page.get_by_text(name, exact=True)).to_be_visible()
            submit.click()

        upload(sample, "601398-synthetic.csv")
        expect(page.get_by_role("heading", name="601398 · 入选")).to_be_visible()
        metrics = page.get_by_test_id("stMetricValue")
        expect(metrics).to_have_text(["12", "10.1", "1000", "1000"])
        reason = page.get_by_text("收盘高于 MA20，且成交额中位数达到门槛", exact=True)
        expect(reason).to_be_visible()
        save_image(page, images, "csv")
        threshold = page.get_by_role("textbox", name="成交额中位数门槛（元）")
        threshold.fill("1001")
        threshold.press("Enter")
        expect(page.get_by_role("heading", name="601398 · 未入选")).to_be_visible()
        expect(page.get_by_text("成交额中位数低于门槛", exact=True)).to_be_visible()
        threshold.fill("1000")
        threshold.press("Enter")

        def select_day(day: int) -> None:
            page.get_by_test_id("stDateInput").get_by_role("button").last.click()
            page.get_by_role("gridcell").get_by_role("button", name=f"2026年3月{day}日").click()

        select_day(26)
        expect(page.get_by_role("heading", name="601398 · 不可判断")).to_be_visible()
        expect(page.get_by_text("历史不足，仅有 19/20 条观测", exact=True)).to_be_visible()
        page.wait_for_function(
            """() => { const t = document.querySelector('.js-plotly-plot')?.data;
            return t?.[0]?.x.at(-1) === '2026-03-26' && t[1].y.every(v => v === null); }"""
        )
        select_day(27)
        expect(metrics).to_have_text(["12", "10.1", "1000", "1000"])
        upload(sample.splitlines()[0] + "\n601398,2026-03-30,8,0,合成示例".encode(), "later.csv")
        expect(page.get_by_text("later.csv", exact=True)).to_be_visible()
        select_day(30)
        expect(metrics.first).to_have_text("8")
        select_day(27)
        expect(metrics).to_have_text(["12", "10.1", "1000", "1000"])
        upload(sample.replace("成交额(元)".encode(), "成交量(股)".encode()), "volume.csv")
        expect(page.get_by_text("请勿使用成交量", exact=False).first).to_be_visible()
        expect(metrics).to_have_count(0)
        print("Verified CSV upload, three outcomes, appended dates, replay and volume rejection.")


def run_tushare(browser: Browser, preferences: Path) -> None:
    with (
        server(preferences, offline_tushare=True) as url,
        session(browser, url, watchlist=False) as page,
    ):
        update = page.get_by_role("button", name="更新行情", exact=True)
        expect(update).to_be_disabled()
        expect(page.get_by_text("尚未获取行情", exact=True)).to_be_visible()
        page.get_by_text("启用本页真实行情请求，用于本人非商业查看", exact=True).click()
        update.click()
        expect(page.get_by_role("heading", name="601398.SH · 入选")).to_be_visible()
        expect(page.get_by_test_id("stMetricValue")).to_have_text(["12", "10.1", "1000", "1000"])
        page.wait_for_function(
            """() => { const t = document.querySelector('.js-plotly-plot')?.data;
            return t?.[0]?.y.at(-1) === 12 && t[1].y.at(-1) === 10.1
                && t[2].name === '成交额' && t[2].y.at(-1) === 1000; }"""
        )
        page.get_by_text("每天 18:00 自动刷新自选池", exact=True).click()
        page.get_by_role("textbox", name="定时自选池（最多 10 只）").fill("601398,000001")
        page.get_by_role("button", name="开启每日自动刷新").click()
        expect(page.get_by_text("下次更新", exact=False)).to_be_visible()
        # A fresh browser session observes the same in-process timer without reusing consent.
        with session(browser, url, watchlist=False) as reopened:
            expect(reopened.get_by_role("button", name="更新行情")).to_be_disabled()
            reopened.get_by_role("button", name="停止自动刷新").click()
            expect(reopened.get_by_role("button", name="停止自动刷新")).to_have_count(0)
        page.get_by_role("textbox", name="股票代码").fill("000001.SZ")
        page.get_by_role("textbox", name="股票代码").press("Enter")
        update.click()
        expect(page.get_by_text("更新失败。Token 无效", exact=False)).to_be_visible()
        expect(page.get_by_test_id("stMetricValue")).to_have_count(0)
        expect(page.locator(".js-plotly-plot")).to_have_count(0)
        assert "offline-browser-fixture" not in page.locator("body").inner_text()
    print(
        "Verified offline Tushare manual refresh, units, errors and cross-session timer controls."
    )


def run_single_stock(browser: Browser, preferences: Path, images: Path | None = None) -> None:
    """Check real Plotly canvases and tab navigation using only fictional bars."""
    with server(preferences) as url, session(browser, url, watchlist=False) as page:
        expect(page.get_by_role("tab", name="K 线与指标")).to_be_visible()
        page.wait_for_function(
            """() => { const plot = document.querySelector('.js-plotly-plot');
            return plot?.data?.[0]?.type === 'candlestick' && plot.data[0].x.length === 60
                && plot.data.some(t=>t.name === '成交额'); }"""
        )
        if images:
            images.mkdir(parents=True, exist_ok=True)
            page.get_by_role("tab", name="K 线与指标").evaluate(
                "el => el.scrollIntoView({block: 'start'})"
            )
            page.screenshot(path=images / "demo-indicators.png", animations="disabled")
        page.get_by_role("radiogroup", name="走势图显示范围").get_by_text("20", exact=True).click()
        page.wait_for_function(
            "() => document.querySelector('.js-plotly-plot')?.data[0].x.length === 20"
        )
        page.get_by_role("tab", name="策略回测").click()
        page.wait_for_function(
            """() => [...document.querySelectorAll('.js-plotly-plot')].some(p =>
            p.data?.[0]?.name === '策略' && p.data[1]?.name === '买入持有' &&
            p.data[1].x.length === 120)"""
        )
        expect(page.get_by_role("heading", name="逐笔成交")).to_be_visible()
        if images:
            page.set_viewport_size({"width": 1440, "height": 1150})
            page.get_by_role("tabpanel", name="策略回测").locator(".js-plotly-plot").first.evaluate(
                "el => el.scrollIntoView({block: 'start'})"
            )
            page.screenshot(path=images / "demo-backtest.png", animations="disabled")
            page.set_viewport_size({"width": 1440, "height": 1000})
        page.get_by_text("双均线金叉死叉", exact=True).click()
        expect(page.get_by_role("spinbutton", name="策略快均线")).to_be_visible()
        page.wait_for_function(
            """() => [...document.querySelectorAll('.js-plotly-plot')].some(p =>
            p.data?.[0]?.name === '策略' && p.data[1]?.name === '买入持有' &&
            p.data[1].x.length === 120 && p.data[0].y.at(-1) !== p.data[1].y.at(-1))"""
        )
        expect(page.get_by_role("heading", name="逐笔成交")).to_be_visible()
        page.get_by_text("每日持仓与现金账本", exact=True).click()
        expect(
            page.get_by_role("tabpanel", name="策略回测").get_by_test_id("stDataFrame").last
        ).to_be_visible()
        page.get_by_text("日线 CSV", exact=True).click()
        page.get_by_role("textbox", name="股票代码").fill("601398.SH")
        page.get_by_role("textbox", name="股票代码").press("Enter")
        csv = (
            "ts_code,trade_date,open,high,low,close,volume_shares,数据性质\n"
            "601398.SH,2026-03-02,10,11,9,10,500,合成示例\n"
            "601398.SH,2026-03-03,10,11,9,11,600,合成示例\n"
        )
        page.locator('input[type="file"]').set_input_files(
            {"name": "demo.csv", "mimeType": "text/csv", "buffer": csv.encode()}
        )
        expect(page.get_by_text("demo.csv", exact=True)).to_be_visible()
        page.get_by_role("button", name="导入并筛选").click()
        expect(page.get_by_role("heading", name="601398.SH · 不可判断")).to_be_visible()
        page.get_by_role("tab", name="K 线与指标").click()
        assert traces(page, "2026-03-03", 11)[0]["values"] == [10, 11]
        page.get_by_role("tab", name="策略回测").click()
        page.get_by_role("radiogroup", name="绩效与账本").get_by_text(
            "买入持有", exact=True
        ).click()
        expect(page.get_by_role("heading", name="逐笔成交")).to_be_visible()
        expect(
            page.get_by_role("tabpanel", name="策略回测").get_by_test_id("stDataFrame").first
        ).to_be_visible()
        page.get_by_text("A 股撮合与绩效设置", exact=True).click()
        page.get_by_text("A 股标准", exact=True).click()
        expect(page.get_by_role("textbox", name="单笔最低佣金（元）")).to_have_value("5.00")
        page.get_by_text("显示专业绩效与月度收益热力图", exact=True).click()
        page.wait_for_function(
            """() => [...document.querySelectorAll('.js-plotly-plot')].some(p =>
            p.data?.[0]?.type === 'heatmap' && p.data[0].x.length === 12)"""
        )
        page.get_by_text("离线演示（免 Token）", exact=True).click()
        page.get_by_text("除权送转对比", exact=True).click()
        # Wait for the replacement demo to render before interacting with its tab.
        expect(page.get_by_text("2024-05-22 除权，每股旧股变为", exact=False)).to_be_visible()
        page.get_by_role("tab", name="策略回测").click()
        page.get_by_text("时点动态前复权", exact=True).click()
        expect(page.get_by_role("heading", name="除权日策略对比")).to_be_visible()
        page.get_by_text("日线 CSV", exact=True).click()
        page.get_by_text("保存到本机私有股票池", exact=True).click()
        save = page.get_by_role("button", name="将当前股票行情存入本机私有股票池")
        expect(save).to_be_disabled()
        page.get_by_text("确认仅用于本人本机非商业研究", exact=True).click()
        save.click()
        expect(page.get_by_text("已保存至本机股票池，本次新增 2 条。")).to_be_visible()
        page.get_by_text("自选股筛选", exact=True).click()
        page.get_by_text("本机私有股票池 SQLite", exact=True).click()
        expect(page.get_by_role("heading", name="本机私有股票池", exact=True)).to_be_visible()
        page.get_by_role("tab", name="K 线与指标").click()
        assert traces(page, "2026-03-03", 11)[0]["values"] == [10, 11]
        page.get_by_text("内置 20 股多风格样本池", exact=True).click()
        expect(page.get_by_role("heading", name="20 股多风格合成样本池")).to_be_visible()
    print("Verified synthetic demo and CSV, standard fees, monthly heatmap and ex-date comparison.")


def run_rotation_page(browser: Browser, preferences: Path) -> None:
    """Verify actual chart rendering and source isolation on the portfolio page."""
    with server(preferences) as url, session(browser, url, watchlist=False) as page:
        page.get_by_text("组合选股与轮动回测", exact=True).click()
        snapshot = page.get_by_role("tab", name="横截面多因子选股快照")
        expect(snapshot).to_have_attribute("aria-selected", "true")
        expect(
            page.get_by_role("tabpanel", name="横截面多因子选股快照").get_by_test_id("stDataFrame")
        ).to_be_visible()
        page.get_by_role("tab", name="多股轮动回测与 Alpha 归因").click()
        page.get_by_role("button", name="运行轮动回测").click()
        page.wait_for_function(
            """() => {
            const plots = [...document.querySelectorAll('.js-plotly-plot')];
            return plots.some(p => p.data?.[0]?.name === '轮动策略' &&
                p.data[1]?.name === '同源合成宽基' && p.data[0].x.length === 200 &&
                p.data[0].customdata[0] === '1') &&
                plots.some(p => p.data?.[0]?.name === '累计超额' && p.data[0].y[0] === 0) &&
                plots.some(p => p.data?.[0]?.type === 'heatmap' && p.data[0].x.length === 12);
            }"""
        )
        page.get_by_text("本机私有股票池 SQLite", exact=True).click()
        expect(page.get_by_text("2 只", exact=False)).to_be_visible()
        expect(page.locator(".js-plotly-plot")).to_have_count(0)
        assert not (preferences / "data" / "personal").exists()
    print("Verified rotation tabs, 200-day NAV, benchmark, excess, heatmap and empty private pool.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--csv-only", action="store_true", help="verify the personal CSV workflow")
    parser.add_argument(
        "--rotation", action="store_true", help="verify both portfolio research tabs"
    )
    parser.add_argument(
        "--single-stock", action="store_true", help="verify indicators and backtest"
    )
    parser.add_argument(
        "--tushare-offline", action="store_true", help="use only synthetic HTTP responses"
    )
    options = parser.parse_args()
    with TemporaryDirectory(prefix="quantpilot-browser-") as scratch, sync_playwright() as driver:
        browser = driver.chromium.launch(channel=options.channel)
        try:
            if options.rotation:
                run_rotation_page(browser, Path(scratch))
            elif options.single_stock:
                run_single_stock(browser, Path(scratch), options.screenshots)
            elif options.tushare_offline:
                run_tushare(browser, Path(scratch))
            elif options.csv_only:
                run_csv(browser, Path(scratch), options.screenshots)
            else:
                run(browser, Path(scratch), options.screenshots)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
