import io
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st
from dateutil.relativedelta import relativedelta

# ----------------------------- SETTINGS -----------------------------
GST_RATE = 0.18              # 18% GST
MAX_AGE = 58                 # age cap: age + tenure must not exceed 58
PER = 100000                 # rates in the sheet are per lakh of Sum Assured
MIN_SA = 10000               # from bank calculator: SA >= 10,000
MAX_SA = 2000000             # from bank calculator: SA <= 20 lakh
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


def nml_limit(age: int) -> int:
    """Non-Medical Limit by age (from the bank's calculator)."""
    if age <= 40:
        return 5000000
    if age <= 50:
        return 4000000
    if age <= 60:
        return 2000000
    return 0


def gst_amount(net: int, igst: bool) -> int:
    """GST exactly like the bank sheet: each tax rounded separately."""
    if igst:
        return round(net * 0.18)
    return 2 * round(net * 0.09)


def net_from_gross(gross: float, igst: bool) -> int:
    """Finds the whole-rupee net premium whose (net + GST) equals the gross."""
    guess = round(gross / (1 + GST_RATE))
    for n in sorted(range(guess - 3, guess + 4), key=lambda x: abs(x - guess)):
        if n + gst_amount(n, igst) == round(gross):
            return n
    return guess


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


EMPTY = dict(Age=None, Tenure=None, Net=None, GST=None, Rate=None, SA=None,
             SA_Check=None, NML=None)


def calc_row(dob, end_date, gross_premium, rates, today, igst=True, loan_amount=None):
    """Gross premium -> Sum Assured. Returns a dict of results + Remark."""
    r = dict(EMPTY)
    try:
        if pd.isna(dob) or pd.isna(end_date) or pd.isna(gross_premium):
            r["Remark"] = "Missing DOB / End date / Premium"
            return r

        dob = pd.to_datetime(dob).date()
        end_date = pd.to_datetime(end_date).date()

        age = full_years(dob, today)                      # age last birthday
        date_tenure = rounded_years(today, end_date)      # years left (6+ months rounds up)
        tenure = min(date_tenure, MAX_AGE - age)          # cap: age + tenure <= 58
        r["Age"], r["Tenure"] = age, tenure

        t_min, t_max = min(rates.columns), max(rates.columns)
        a_min, a_max = min(rates.index), max(rates.index)

        if age > MAX_AGE:
            r["Remark"] = f"Age {age} is above {MAX_AGE}"
            return r
        if age < a_min or age > a_max:
            r["Remark"] = f"Age {age} not in rate table"
            return r
        if tenure < t_min:
            r["Remark"] = f"Tenure {tenure} yr(s) is below minimum {t_min}"
            return r
        if tenure > t_max:
            tenure = t_max                                # table stops at 15 yrs
            r["Tenure"] = tenure

        rate = float(rates.loc[age, tenure])              # per lakh of SA
        net = net_from_gross(float(gross_premium), igst)  # premium without GST
        gst = round(float(gross_premium)) - net
        sa = round(net / rate * PER)

        # checks taken from the bank's calculator
        if sa < MIN_SA:
            chk = f"SA below {MIN_SA:,}"
        elif sa > MAX_SA:
            chk = "SA above 20 lakh"
        elif loan_amount is not None and not pd.isna(loan_amount) and sa > float(loan_amount):
            chk = "SA above loan amount"
        else:
            chk = "OK"

        r.update(Net=net, GST=gst, Rate=rate, SA=sa, SA_Check=chk,
                 NML="Within NML" if sa <= nml_limit(age) else "Beyond NML",
                 Remark="OK")
        return r
    except Exception as e:
        r["Remark"] = f"Error: {e}"
        return r


# ------------------------------- UI ---------------------------------
st.set_page_config(page_title="Sum Assured Calculator", layout="wide")
st.title("Sum Assured Calculator")

rates = load_rates(str(find_rate_file()))

c0, c00 = st.columns(2)
today = c0.date_input("Calculation date (today)", value=date.today(),
                      min_value=date(2000, 1, 1), max_value=date(2100, 12, 31),
                      format=DATE_FMT)
gst_mode = c00.radio("GST type", ["IGST 18%", "CGST 9% + SGST 9%"], horizontal=True,
                     help="Total is almost the same; only rounding differs by ₹1. "
                          "The bank's sheet currently calculates IGST.")
igst = gst_mode == "IGST 18%"

st.caption(
    f"Tenure = years from calculation date to End Date (6+ extra months rounds up), "
    f"capped at {MAX_AGE} − age. Net premium = Gross ÷ {1 + GST_RATE:.2f}. "
    f"Sum Assured = Net premium ÷ Rate × {PER:,}."
)

tab1, tab2 = st.tabs(["Single case", "Upload file"])

# ---- Single case ----
with tab1:
    c1, c2, c3, c4 = st.columns(4)
    dob = c1.date_input("Date of Birth", value=date(1985, 1, 1),
                        min_value=date(1940, 1, 1), max_value=today, format=DATE_FMT)
    end_dt = c2.date_input("End Date", value=today + relativedelta(years=5),
                           min_value=date(2000, 1, 1), max_value=date(2100, 12, 31),
                           format=DATE_FMT)
    prem = c3.number_input("Gross Premium (incl. GST)", min_value=0.0, value=10000.0, step=100.0)
    loan = c4.number_input("Loan amount (optional, 0 = skip)", min_value=0.0, value=0.0, step=10000.0)

    if st.button("Calculate", type="primary"):
        r = calc_row(dob, end_dt, prem, rates, today, igst, loan if loan > 0 else None)
        if r["Remark"] != "OK":
            st.error(r["Remark"])
        else:
            m = st.columns(6)
            m[0].metric("Age", r["Age"])
            m[1].metric("Tenure (yrs)", r["Tenure"])
            m[2].metric("Net Premium", f"₹{r['Net']:,}")
            m[3].metric("GST", f"₹{r['GST']:,}")
            m[4].metric("Rate (per lakh)", r["Rate"])
            m[5].metric("Sum Assured", f"₹{r['SA']:,}")
            st.write(f"**NML:** {r['NML']}   |   **SA check:** {r['SA_Check']}")
            if r["SA_Check"] != "OK":
                st.warning(r["SA_Check"])

# ---- Bulk upload ----
with tab2:
    up = st.file_uploader("Upload customer data (Excel or CSV)", type=["xlsx", "xls", "csv"])
    if up:
        data = pd.read_csv(up) if up.name.lower().endswith(".csv") else pd.read_excel(up)
        st.write("Preview", data.head())

        cols = list(data.columns)
        c1, c2, c3, c4 = st.columns(4)
        dob_col = c1.selectbox("Date of Birth column", cols)
        end_col = c2.selectbox("End Date column", cols)
        prem_col = c3.selectbox("Gross Premium column", cols)
        loan_col = c4.selectbox("Loan amount column (optional)", ["(none)"] + cols)

        if st.button("Calculate all", type="primary"):
            d = data.copy()
            d[dob_col] = parse_date(d[dob_col])
            d[end_col] = parse_date(d[end_col])
            d[prem_col] = pd.to_numeric(d[prem_col], errors="coerce")
            loans = (pd.to_numeric(d[loan_col], errors="coerce")
                     if loan_col != "(none)" else pd.Series([None] * len(d), index=d.index))

            rows = [calc_row(d.at[i, dob_col], d.at[i, end_col], d.at[i, prem_col],
                             rates, today, igst, loans.at[i]) for i in d.index]
            res = pd.DataFrame(rows, index=d.index)[
                ["Age", "Tenure", "Net", "GST", "Rate", "SA", "SA_Check", "NML", "Remark"]]
            res.columns = ["Age", "Tenure (yrs)", "Net Premium", "GST", "Rate (per lakh)",
                           "Sum Assured", "SA Check", "NML", "Remark"]

            out = pd.concat([data, res], axis=1)
            out[dob_col] = d[dob_col].dt.strftime(PY_FMT)     # DD-MM-YYYY
            out[end_col] = d[end_col].dt.strftime(PY_FMT)

            st.success(f"{(res['Remark'] == 'OK').sum()} of {len(out)} rows calculated")
            st.dataframe(out, use_container_width=True)

            buf = io.BytesIO()
            out.to_excel(buf, index=False)
            st.download_button("Download result (Excel)", buf.getvalue(),
                               file_name="sum_assured_result.xlsx")
