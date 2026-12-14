"""
코스피 시가총액 상위 30개 종목 Stoch RSI 계산 스크립트

- 최초 실행 시 시총 상위 30개 종목을 확정하여 top30_codes.json 에 저장합니다.
  (이후에는 이 파일이 있으면 재계산하지 않고 그대로 사용 -> "고정 리스트")
  리스트를 다시 뽑고 싶으면 top30_codes.json 을 삭제하고 재실행하세요.
- 종목별 일봉 데이터를 받아 주봉/월봉으로 리샘플링합니다.
- Stoch RSI(14,14,3,3) 를 일봉/주봉/월봉 기준으로 각각 계산합니다.
- 결과를 data.json 으로 저장합니다. index.html 이 이 파일을 읽어서 화면에 표시합니다.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd
import pandas_ta as ta
import requests

try:
    from pykrx import stock
except Exception as e:
    # pykrx 1.2.x는 import 시점에 KRX 로그인을 시도한다. KRX 서버가 JSON이 아닌
    # 응답(점검/차단 페이지 등)을 주면 로그인 코드에서 예외가 발생해 스크립트 전체가
    # 시작도 못 하고 죽는다. 개별 종목 일봉은 로그인 없이도 조회되므로, 자격 증명을
    # 비우고 다시 import해서 로그인 없는 모드로라도 수집을 계속한다.
    # (ETF 등 로그인이 필요한 조회는 종목별 예외 처리 + 이전 데이터 유지로 방어)
    print(f"WARN pykrx import 실패({e}) - KRX 로그인 없이 재시도합니다.")
    os.environ.pop("KRX_ID", None)
    os.environ.pop("KRX_PW", None)
    for _name in [n for n in sys.modules if n == "pykrx" or n.startswith("pykrx.")]:
        del sys.modules[_name]
    from pykrx import stock

CODES_FILE = "top30_codes.json"
OUTPUT_FILE = "data.json"
HISTORY_DAYS = 1650  # 월봉 Stoch RSI(14,14,3,3)가 안정적으로 나오려면 최소 30개월치 이상 필요 -> 약 4.5년치 확보
KST = timezone(timedelta(hours=9))  # GitHub Actions 서버는 UTC로 동작하므로 한국 시간(KST) 명시 필요

# 장 운영 시간(정규장 + 시간외 단일가): 평일 09:00 ~ 20:00 KST.
# GitHub의 schedule 실행은 수 시간씩 지연되어 새벽/주말에 뒤늦게 실행되는 경우가 확인되어,
# cron에만 의존하지 않고 스크립트가 실제 실행 시각을 직접 확인해 장외 시간이면 아무 작업 없이 종료한다.
# (마지막 20:03 실행이 약간 지연돼도 수집되도록 종료 시각에 30분 여유를 둔다)
MARKET_START_MIN = 9 * 60          # 09:00
MARKET_END_MIN = 20 * 60 + 30      # 20:30


def is_market_hours(now_kst):
    if now_kst.weekday() >= 5:  # 토(5), 일(6)
        return False
    minutes = now_kst.hour * 60 + now_kst.minute
    return MARKET_START_MIN <= minutes <= MARKET_END_MIN


def get_top30_codes():
    if os.path.exists(CODES_FILE):
        with open(CODES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)

    # 장중에 실행되면 당일 시가총액이 아직 확정되지 않아 빈 데이터가 올 수 있고,
    # 최근 KRX 정책 변경으로 일부 종목의 시가총액이 0/결측으로 내려오는 경우도 있어
    # "유효한 시가총액이 30개 이상 확보될 때까지" 하루씩 뒤로 가며 재시도 (최대 10일)
    cap_df = None
    for i in range(10):
        try_date = (datetime.now(KST) - timedelta(days=i)).strftime("%Y%m%d")
        try:
            candidate = stock.get_market_cap(try_date, market="KOSPI")
        except Exception:
            candidate = None

        if candidate is None or candidate.empty or "시가총액" not in candidate.columns:
            continue

        candidate = candidate.copy()
        candidate["시가총액"] = pd.to_numeric(candidate["시가총액"], errors="coerce")
        candidate = candidate[candidate["시가총액"] > 0]

        if len(candidate) >= 30:
            cap_df = candidate
            print(f"시가총액 기준일 확정: {try_date} (유효 종목 {len(candidate)}개)")
            break
        else:
            print(f"{try_date}: 유효 시가총액 {len(candidate)}개 (30개 미만) -> 이전 날짜로 재시도")

    if cap_df is None:
        raise RuntimeError("최근 10일 내 유효한 시가총액 데이터(30개 이상)를 찾지 못했습니다.")

    cap_df_full = cap_df.sort_values("시가총액", ascending=False)
    cap_df = cap_df_full.head(30)

    # 디버그: 실제로 시총 상위 종목이 맞는지 로그로 확인
    for code, cap in cap_df["시가총액"].head(5).items():
        print(f"  상위: {code} {stock.get_market_ticker_name(code)}  시총={cap:,.0f}")

    # 디버그: 우선주 등 자주 문의되는 종목이 몇 위인지, 30위 안에 들었는지 확인
    watch_codes = {"005935": "삼성전자우", "000270": "기아", "051910": "LG화학", "066570": "LG전자"}
    ranks = {code: i + 1 for i, code in enumerate(cap_df_full.index)}
    for code, label in watch_codes.items():
        if code in ranks:
            cap = cap_df_full.loc[code, "시가총액"]
            print(f"  참고: {label}({code}) 시총 순위 {ranks[code]}위 (시총={cap:,.0f}) -> {'TOP30 포함' if ranks[code] <= 30 else 'TOP30 밖'}")
        else:
            print(f"  참고: {label}({code}) 이번 기준일 데이터 없음")

    codes = []
    for code in cap_df.index:
        name = stock.get_market_ticker_name(code)
        codes.append({"code": code, "name": name})

    with open(CODES_FILE, "w", encoding="utf-8") as f:
        json.dump(codes, f, ensure_ascii=False, indent=2)

    return codes


def calc_stochrsi(df, return_series=False):
    """OHLCV DataFrame(일/주/월봉 공용) -> 최근 %K, %D 값 (return_series=True면 전체 시계열도 함께 반환)"""
    if df is None or len(df) < 30:
        return (None, None) if return_series else None
    try:
        result = ta.stochrsi(df["종가"], length=14, rsi_length=14, k=3, d=3)
    except Exception:
        return (None, None) if return_series else None
    if result is None or result.empty:
        return (None, None) if return_series else None

    k_cols = [c for c in result.columns if c.startswith("STOCHRSIk")]
    d_cols = [c for c in result.columns if c.startswith("STOCHRSId")]
    if not k_cols or not d_cols:
        return (None, None) if return_series else None

    last = result.iloc[-1]
    k_val, d_val = last[k_cols[0]], last[d_cols[0]]
    if pd.isna(k_val) or pd.isna(d_val):
        return (None, None) if return_series else None

    latest = {"k": round(float(k_val), 2), "d": round(float(d_val), 2)}
    if not return_series:
        return latest
    return latest, result[[k_cols[0], d_cols[0]]].rename(columns={k_cols[0]: "k", d_cols[0]: "d"})


def build_history(df, stoch_series, n=90):
    """차트용: 최근 n개 봉(일/주 공용)의 OHLC + 거래량 + 이동평균(5/20/60/120) + Stoch %K/%D"""
    cols = ["시가", "고가", "저가", "종가"]
    has_volume = "거래량" in df.columns
    if has_volume:
        cols.append("거래량")
    merged = df[cols].copy()
    merged["ma5"] = df["종가"].rolling(5).mean()
    merged["ma20"] = df["종가"].rolling(20).mean()
    merged["ma60"] = df["종가"].rolling(60).mean()
    merged["ma120"] = df["종가"].rolling(120).mean()
    if stoch_series is not None:
        merged = merged.join(stoch_series)
    merged = merged.tail(n)

    history = []
    for idx, row in merged.iterrows():
        entry = {
            "date": idx.strftime("%Y-%m-%d"),
            "o": round(float(row["시가"])),
            "h": round(float(row["고가"])),
            "l": round(float(row["저가"])),
            "c": round(float(row["종가"])),
        }
        if has_volume and pd.notna(row.get("거래량")):
            entry["v"] = int(row["거래량"])
        for ma_key in ("ma5", "ma20", "ma60", "ma120"):
            if pd.notna(row.get(ma_key)):
                entry[ma_key] = round(float(row[ma_key]))
        if "k" in merged.columns and pd.notna(row.get("k")):
            entry["k"] = round(float(row["k"]), 2)
        if "d" in merged.columns and pd.notna(row.get("d")):
            entry["d"] = round(float(row["d"]), 2)
        history.append(entry)
    return history


def resample_ohlcv(df, rule):
    agg = {"시가": "first", "고가": "max", "저가": "min", "종가": "last", "거래량": "sum"}
    return df.resample(rule).agg(agg).dropna()


def clean_ohlcv_df(df):
    """종가 0 이하(상장폐지/거래정지 등) 및 거래량 0인 행을 제거.
    특히 ETF는 거래가 안 된 날에도 직전 종가가 그대로 반복 입력되는 경우가 있는데,
    이런 '가짜 보합' 행을 걸러내지 않으면 RSI 계산 창(14일) 안의 값이 전부 동일해져
    Stoch RSI가 0/0 형태가 되면서 0·50·100 같은 극단값에 장기간 고정되는 왜곡이 생긴다."""
    df = df[df["종가"] > 0]
    if "거래량" in df.columns:
        df = df[df["거래량"] > 0]
    return df


EXTRA_STOCKS_FILE = "extra_stocks.json"  # TOP30 밖이라도 관심종목으로 개별 추적할 종목 목록
ETF_CODES = {"0177N0", "379810", "411060", "458730", "484880"}  # 관심종목용 ETF는 일반 종목과 다른 pykrx 함수로 조회해야 함

NAVER_REALTIME_URL = "https://polling.finance.naver.com/api/realtime/domestic/stock/{codes}"


def fetch_overtime_prices(codes):
    """네이버 금융 비공식 API로 시간외 단일가 + 실시간 등락률을 일괄 조회.
    pykrx는 전일 종가 데이터가 간혹 실제와 다르게 저장되어 있어(특히 최근 상장/고변동 종목) 등락률이
    부정확할 수 있음이 확인됨 -> 등락률은 이 네이버 값을 우선 사용하고, pykrx는 종가/차트 데이터 전용으로만 쓴다.
    비공식 API라 실패할 수 있으므로, 실패해도 전체 작업이 중단되지 않도록 방어적으로 처리한다."""
    result = {}
    codes = [c for c in codes if c]
    if not codes:
        return result
    try:
        url = NAVER_REALTIME_URL.format(codes=",".join(codes))
        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        payload = resp.json()
        for item in payload.get("datas", []):
            code = item.get("itemCode") or item.get("symbolCode") or item.get("code")
            if not code:
                continue
            entry = {}

            # 실시간 등락률(전일 대비) - pykrx의 전일 종가 오류를 우회하기 위한 진짜 기준값
            ratio_raw = item.get("fluctuationsRatio")
            if ratio_raw is not None:
                try:
                    entry["naver_change_pct"] = float(ratio_raw)
                except (TypeError, ValueError):
                    pass

            # 시간외 단일가
            over = item.get("overMarketPriceInfo")
            if over:
                over_price_raw = over.get("overPrice")
                if over_price_raw:
                    try:
                        over_price = float(str(over_price_raw).replace(",", ""))
                        if over_price > 0:
                            entry["over_price"] = over_price
                            entry["over_session"] = over.get("tradingSessionType")  # PRE_MARKET / AFTER_MARKET
                            entry["over_market_status"] = over.get("overMarketStatus")  # OPEN / CLOSE
                    except ValueError:
                        pass

            if entry:
                result[code] = entry
    except Exception as e:
        print(f"WARN 네이버 실시간 조회 실패(무시하고 진행): {e}")
    return result



def get_close_and_change(df, last_row):
    """종가/등락률 계산. pykrx가 제공하는 등락률 컬럼을 우선 사용하고,
    해당 컬럼이 없거나 비어 있을 때만 전일 종가 대비 직접 계산으로 대체한다.
    (참고: pykrx의 등락률 자체가 부정확할 수 있어, 최종 등락률은 main()에서 네이버 실시간 값으로 다시 덮어쓴다.)"""
    close = int(last_row["종가"])
    if "등락률" in df.columns and pd.notna(last_row.get("등락률")):
        change_pct = round(float(last_row["등락률"]), 2)
    else:
        prev_close = df.iloc[-2]["종가"] if len(df) > 1 else last_row["종가"]
        change_pct = round((last_row["종가"] - prev_close) / prev_close * 100, 2)
    return close, change_pct


def fetch_stock_entry(code, name, start_str, end_str):
    """단일 종목의 일봉을 받아 KOSPI 종목과 동일한 스키마로 구성 (TOP30 여부와 무관, ETF 포함)"""
    if code in ETF_CODES:
        df = stock.get_etf_ohlcv_by_date(start_str, end_str, code)
    else:
        df = stock.get_market_ohlcv(start_str, end_str, code)
    df.index = pd.to_datetime(df.index)
    df = clean_ohlcv_df(df)

    daily, daily_stoch_series = calc_stochrsi(df, return_series=True)
    weekly_df = resample_ohlcv(df, "W")
    weekly, weekly_stoch_series = calc_stochrsi(weekly_df, return_series=True)
    monthly_df = resample_ohlcv(df, "ME")
    monthly, monthly_stoch_series = calc_stochrsi(monthly_df, return_series=True)

    history_daily = build_history(df, daily_stoch_series, n=90)
    history_weekly = build_history(weekly_df, weekly_stoch_series, n=78)
    history_monthly = build_history(monthly_df, monthly_stoch_series, n=48)

    last_row = df.iloc[-1]
    close, change_pct = get_close_and_change(df, last_row)

    return {
        "code": code,
        "name": name,
        "close": close,
        "change_pct": change_pct,
        "daily": daily,
        "weekly": weekly,
        "monthly": monthly,
        "history": {
            "daily": history_daily,
            "weekly": history_weekly,
            "monthly": history_monthly,
        },
    }


def load_previous_entries():
    """이전 data.json에서 종목별 결과를 읽어 둔다. 수집에 실패한 종목은
    error 스텁으로 덮어쓰지 않고 이전 값을 유지하기 위함이다."""
    previous = {}
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        for entry in data.get("stocks", []) + data.get("extra_stocks", []):
            if "error" not in entry and entry.get("code"):
                previous[entry["code"]] = entry
    except Exception:
        pass
    return previous


def main():
    now_kst = datetime.now(KST)
    is_manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"  # 수동 실행(Run workflow)은 시간과 무관하게 항상 실행
    if not is_manual and not is_market_hours(now_kst):
        print(f"장외 시간({now_kst.strftime('%Y-%m-%d %a %H:%M')} KST) - 지연된 예약 실행으로 판단하고 업데이트를 건너뜁니다.")
        return

    codes = get_top30_codes()
    previous = load_previous_entries()

    end = datetime.now(KST)  # 작업 시작 시각. 데이터 조회 종료일 + 화면에 표시할 "기준 시각"으로 재사용
    start = end - timedelta(days=HISTORY_DAYS)
    start_str, end_str = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    results = []
    for item in codes:
        code, name = item["code"], item["name"]
        try:
            df = stock.get_market_ohlcv(start_str, end_str, code)
            df.index = pd.to_datetime(df.index)
            df = clean_ohlcv_df(df)

            daily, daily_stoch_series = calc_stochrsi(df, return_series=True)
            weekly_df = resample_ohlcv(df, "W")
            weekly, weekly_stoch_series = calc_stochrsi(weekly_df, return_series=True)
            monthly_df = resample_ohlcv(df, "ME")
            monthly, monthly_stoch_series = calc_stochrsi(monthly_df, return_series=True)

            history_daily = build_history(df, daily_stoch_series, n=90)
            history_weekly = build_history(weekly_df, weekly_stoch_series, n=78)  # 약 1.5년치
            history_monthly = build_history(monthly_df, monthly_stoch_series, n=48)  # 약 4년치

            last_row = df.iloc[-1]
            close, change_pct = get_close_and_change(df, last_row)

            results.append({
                "code": code,
                "name": name,
                "close": close,
                "change_pct": change_pct,
                "daily": daily,
                "weekly": weekly,
                "monthly": monthly,
                "history": {
                    "daily": history_daily,
                    "weekly": history_weekly,
                    "monthly": history_monthly,
                },
            })
            print(f"OK  {name}({code})")
        except Exception as e:
            if code in previous:
                results.append({**previous[code], "stale": True})
                print(f"FAIL {name}({code}): {e} -> 이전 데이터 유지")
            else:
                results.append({"code": code, "name": name, "error": str(e)})
                print(f"FAIL {name}({code}): {e}")

    top30_codes_set = {item["code"] for item in codes}
    extra_results = []
    if os.path.exists(EXTRA_STOCKS_FILE):
        with open(EXTRA_STOCKS_FILE, "r", encoding="utf-8") as f:
            extra_stocks = json.load(f)
        for item in extra_stocks:
            code, name = item["code"], item["name"]
            if code in top30_codes_set:
                continue  # 이미 TOP30에 포함되어 있으면 중복 수집 불필요
            try:
                extra_results.append(fetch_stock_entry(code, name, start_str, end_str))
                print(f"OK  (추가종목) {name}({code})")
            except Exception as e:
                if code in previous:
                    extra_results.append({**previous[code], "stale": True})
                    print(f"FAIL (추가종목) {name}({code}): {e} -> 이전 데이터 유지")
                else:
                    extra_results.append({"code": code, "name": name, "error": str(e)})
                    print(f"FAIL (추가종목) {name}({code}): {e}")

    # 시간외 단일가 + 실시간 등락률 보강: pykrx의 전일 종가 오류를 네이버 실시간 값으로 덮어쓴다.
    all_codes = [r["code"] for r in results if "error" not in r] + [r["code"] for r in extra_results if "error" not in r]
    overtime = fetch_overtime_prices(all_codes)
    override_count = 0
    for entry_list in (results, extra_results):
        for entry in entry_list:
            if "error" in entry:
                continue
            over = overtime.get(entry["code"])
            if not over:
                continue
            if "naver_change_pct" in over:
                pykrx_pct = entry["change_pct"]
                naver_pct = round(over["naver_change_pct"], 2)
                if abs(pykrx_pct - naver_pct) >= 0.05:
                    print(f"  [등락률 보정] {entry['name']}({entry['code']}) pykrx={pykrx_pct}% -> 네이버={naver_pct}%")
                    override_count += 1
                entry["change_pct"] = naver_pct
            if "over_price" in over:
                entry["over_price"] = int(over["over_price"])
                entry["over_session"] = over["over_session"]
                entry["over_market_status"] = over["over_market_status"]
                entry["over_change_pct"] = round((over["over_price"] - entry["close"]) / entry["close"] * 100, 2)
    print(f"네이버 등락률 보정: {override_count}개 종목 / 시간외 단일가 반영: {sum(1 for v in overtime.values() if 'over_price' in v)}개 종목")

    output = {
        "updated_at": end.strftime("%Y-%m-%d %H:%M"),  # 작업 시작 시각(예약 시각에 가까움) 기준
        "stocks": results,
        "extra_stocks": extra_results,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"\n저장 완료: {OUTPUT_FILE} ({len(results)}개 종목)")


if __name__ == "__main__":
    main()
