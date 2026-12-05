import io
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st
from dateutil.relativedelta import relativedelta

# ----------------------------- SETTINGS -----------------------------
GST = 0.18                   # 18% GST
MAX_AGE = 58                 # age cap: age + tenure must not exceed 58
PER = 100000                 # rates are per lakh of Sum Assured
DATE_FMT = "DD-MM-YYYY"      # shown on screen
PY_FMT = "%d-%m-%Y"          # used for parsing / output files
# --------------------------------------------------------------------

BASE_DIR = Path(__file__).parent


def find_rate_file() -> Path:
    """Finds the rate Excel in the same folder, whatever its exact name."""
    files = [f for f in BASE_DIR.glob("*.xlsx") if "GCL" in f.name.upper()]
    if not files:
        st.error("Rate file (GCL ... .xlsx) not found in the repo folder.")
        st.stop()
    return files[0]


@st.cache_data
def load_rates(path: str) -> pd.DataFrame:
    df = pd.read_excel(path)
    df = df.rename(columns={df.columns[0]: "Age"})
    df["Age"] = df["Age"].astype(int)
    df = df.set_index("Age")
    df.columns = [int(c) for c in df.columns]   # tenure columns -> int
    return df


def full_years(from_date: date, to_date: date) -> int:
    """Completed years between two dates (age last birthday)."""
    if to_date <= from_date:
        return 0
    return relativedelta(to_date, from_date).years


def rounded_years(from_date: date, to_date: date) -> int:
    """Tenure in years: under 6 extra months -> round down, 6+ months -> round up.
    12y 3m -> 12 ; 12y 8m -> 13"""
    if to_date <= from_date:
        return 0
    rd = relativedelta(to_date, from_date)
    return rd.years + (1 if rd.months >= 6 else 0)


def parse_date(series: pd.Series) -> pd.Series:
    """Reads dates written as DD-MM-YYYY (also real Excel dates)."""
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    txt = series.astype(str).str.strip()
    out = pd.to_datetime(txt, format="%d-%m-%Y", errors="coerce")
    rest = out.isna() & series.notna()
    if rest.any():  # fallback 1: YYYY-MM-DD
        out[rest] = pd.to_datetime(txt[rest], format="%Y-%m-%d", errors="coerce")
    rest = out.isna() & series.notna()
    if rest.any():  # fallback 2: DD/MM/YYYY and other day-first styles
        out[rest] = pd.to_datetime(txt[rest], format="mixed", dayfirst=True, errors="coerce")
    return out


def calc_row(dob, end_date, gross_premium, rates: pd.DataFrame, today: date):
    """Returns (age, tenure, net_premium, rate, sum_assured, remark)."""
    try:
        if pd.isna(dob) or pd.isna(end_date) or pd.isna(gross_premium):
            return None, None, None, None, None, "Missing DOB / End date / Premium"

        dob = pd.to_datetime(dob).date()
        end_date = pd.to_datetime(end_date).date()

        age = full_years(dob, today)                      # age last birthday
        date_tenure = rounded_years(today, end_date)      # years left (6+ months rounds up)
        age_tenure = MAX_AGE - age                        # years left till age 58
        tenure = min(date_tenure, age_tenure)

        t_min, t_max = min(rates.columns), max(rates.columns)
        a_min, a_max = min(rates.index), max(rates.index)

        if age > MAX_AGE:
            return age, tenure, None, None, None, f"Age {age} is above {MAX_AGE}"
        if age < a_min or age > a_max:
            return age, tenure, None, None, None, f"Age {age} not in rate table"
        if tenure < t_min:
            return age, tenure, None, None, None, f"Tenure {tenure} yr(s) is below minimum {t_min}"
        if tenure > t_max:
            tenure = t_max                                # table stops at 15 yrs

        rate = float(rates.loc[age, tenure])              # per lakh of SA
        net_premium = float(gross_premium) / (1 + GST)    # remove 18% GST
        sum_assured = net_premium / rate * PER
        return age, tenure, round(net_premium, 2), rate, round(sum_assured, 2), "OK"
    except Exception as e:
        return None, None, None, None, None, f"Error: {e}"


# ------------------------------- UI ---------------------------------
st.set_page_config(page_title="Sum Assured Calculator", layout="wide")
st.title("Sum Assured Calculator")

rates = load_rates(str(find_rate_file()))
today = st.date_input("Calculation date (today)", value=date.today(),
                      min_value=date(2000, 1, 1), max_value=date(2100, 12, 31),
                      format=DATE_FMT)

st.caption(
    f"Tenure = years from calculation date to End Date (6+ extra months rounds up), "
    f"capped at {MAX_AGE} − age. Net premium = Gross ÷ {1 + GST:.2f}. "
    f"Sum Assured = Net premium ÷ Rate × {PER:,}."
)

tab1, tab2 = st.tabs(["Single case", "Upload file"])

# ---- Single case ----
with tab1:
    c1, c2, c3 = st.columns(3)
    dob = c1.date_input("Date of Birth", value=date(1985, 1, 1),
                        min_value=date(1940, 1, 1), max_value=today, format=DATE_FMT)
    end_dt = c2.date_input("End Date", value=today + relativedelta(years=5),
                           min_value=date(2000, 1, 1), max_value=date(2100, 12, 31),
                           format=DATE_FMT)
    prem = c3.number_input("Gross Premium (incl. GST)", min_value=0.0, value=10000.0, step=100.0)

    if st.button("Calculate", type="primary"):
        age, ten, net, rate, sa, remark = calc_row(dob, end_dt, prem, rates, today)
        if remark != "OK":
            st.error(remark)
        else:
            m = st.columns(5)
            m[0].metric("Age", age)
            m[1].metric("Tenure (yrs)", ten)
            m[2].metric("Net Premium", f"₹{net:,.2f}")
            m[3].metric("Rate (per lakh)", rate)
            m[4].metric("Sum Assured", f"₹{sa:,.0f}")

# ---- Bulk upload ----
with tab2:
    up = st.file_uploader("Upload customer data (Excel or CSV)", type=["xlsx", "xls", "csv"])
    if up:
        data = pd.read_csv(up) if up.name.lower().endswith(".csv") else pd.read_excel(up)
        st.write("Preview", data.head())

        cols = list(data.columns)
        c1, c2, c3 = st.columns(3)
        dob_col = c1.selectbox("Date of Birth column", cols)
        end_col = c2.selectbox("End Date column", cols)
        prem_col = c3.selectbox("Gross Premium column", cols)

        if st.button("Calculate all", type="primary"):
            d = data.copy()
            d[dob_col] = parse_date(d[dob_col])
            d[end_col] = parse_date(d[end_col])
            d[prem_col] = pd.to_numeric(d[prem_col], errors="coerce")

            res = d.apply(
                lambda r: calc_row(r[dob_col], r[end_col], r[prem_col], rates, today),
                axis=1, result_type="expand",
            )
            res.columns = ["Age", "Tenure (yrs)", "Net Premium", "Rate (per lakh)",
                           "Sum Assured", "Remark"]
            out = pd.concat([data, res], axis=1)
            out[dob_col] = d[dob_col].dt.strftime(PY_FMT)     # DD-MM-YYYY
            out[end_col] = d[end_col].dt.strftime(PY_FMT)

            st.success(f"{(res['Remark'] == 'OK').sum()} of {len(out)} rows calculated")
            st.dataframe(out, use_container_width=True)

            buf = io.BytesIO()
            out.to_excel(buf, index=False)
            st.download_button("Download result (Excel)", buf.getvalue(),
                               file_name="sum_assured_result.xlsx")
