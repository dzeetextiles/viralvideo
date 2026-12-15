import os
import requests
import pandas as pd
import streamlit as st
from datetime import datetime, timedelta, timezone

# ---------------- Config ----------------
YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEO_URL = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_CHANNEL_URL = "https://www.googleapis.com/youtube/v3/channels"

DEFAULT_KEYWORDS = [
    "Affair Relationship Stories", "Reddit Update", "Reddit Relationship Advice",
    "Reddit Cheating", "AITA Update", "Open Marriage", "Surviving Infidelity",
    "True Cheating Story", "Reddit Marriage", "Exposed Wife",
]


def get_api_key():
    """API key code mein mat likho: env variable ya Streamlit secrets use karo."""
    key = os.getenv("YOUTUBE_API_KEY", "")
    if not key:
        try:
            key = st.secrets["YOUTUBE_API_KEY"]
        except Exception:
            key = ""
    return key


st.set_page_config(page_title="YouTube Outlier Finder", layout="wide")
st.title("YouTube Outlier Finder")
st.caption("Choti channels par bohot chalne wali videos dhoondo: wahi asli winning topics hain.")

# ---------------- Sidebar ----------------
with st.sidebar:
    st.header("Search Settings")
    api_key = get_api_key() or st.text_input("YouTube API Key", type="password")
    days = st.number_input("Days to search (1-30):", min_value=1, max_value=30, value=7)
    max_subs = st.number_input("Max subscribers", min_value=100, value=5000, step=500)
    max_results = st.slider("Videos per keyword", 5, 50, 15)

# ---------------- Main inputs ----------------
topic_input = st.text_input(
    "Topic / Category likho (multiple topics comma se alag karo):",
    placeholder="e.g. Reddit Cheating, AITA Update, Open Marriage",
)
use_default = st.checkbox("Default keywords bhi use karo", value=False)


# ---------------- Helpers ----------------
def yt_get(url, params):
    r = requests.get(url, params=params, timeout=20)
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", "YouTube API error"))
    return data


def tier(score):
    if score >= 50:
        return "🔥 50x+"
    if score >= 10:
        return "✅ 10-50x"
    if score >= 3:
        return "🟡 3-10x"
    return "⚪ <3x"


def parse_date(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def fetch_all(keywords, days, max_subs, max_results, api_key):
    now = datetime.now(timezone.utc)
    start_date = (now - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = {}  # video_id -> row (duplicates khud hat jayenge)

    progress = st.progress(0.0)
    for i, keyword in enumerate(keywords, start=1):
        data = yt_get(YOUTUBE_SEARCH_URL, {
            "part": "snippet",
            "q": keyword,
            "type": "video",
            "order": "viewCount",
            "publishedAfter": start_date,
            "maxResults": max_results,
            "key": api_key,
        })
        videos = data.get("items", [])
        if not videos:
            st.warning(f"No videos found for: {keyword}")
            progress.progress(i / len(keywords))
            continue

        video_ids = [v["id"]["videoId"] for v in videos if v.get("id", {}).get("videoId")]
        channel_ids = list({v["snippet"]["channelId"] for v in videos if "snippet" in v})

        stats_data = yt_get(YOUTUBE_VIDEO_URL, {
            "part": "statistics", "id": ",".join(video_ids), "key": api_key,
        })
        video_stats = {v["id"]: v["statistics"] for v in stats_data.get("items", [])}

        channel_data = yt_get(YOUTUBE_CHANNEL_URL, {
            "part": "statistics", "id": ",".join(channel_ids), "key": api_key,
        })
        channel_stats = {c["id"]: c["statistics"] for c in channel_data.get("items", [])}

        for video in videos:
            vid = video.get("id", {}).get("videoId")
            if not vid or vid in rows:
                continue
            sn = video["snippet"]
            v_stat = video_stats.get(vid, {})
            c_stat = channel_stats.get(sn.get("channelId"), {})

            if c_stat.get("hiddenSubscriberCount"):
                continue

            views = int(v_stat.get("viewCount", 0))
            subs = int(c_stat.get("subscriberCount", 0))
            if subs >= max_subs:
                continue

            age_days = max((now - parse_date(sn["publishedAt"])).total_seconds() / 86400, 0.5)
            outlier = views / max(subs, 1)
            views_per_day = views / age_days

            rows[vid] = {
                "Keyword": keyword,
                "Title": sn.get("title", "N/A"),
                "Channel": sn.get("channelTitle", "N/A"),
                "Views": views,
                "Subscribers": subs,
                "Outlier Score": round(outlier, 1),
                "Tier": tier(outlier),
                "Age (days)": round(age_days, 1),
                "Views/Day": round(views_per_day),
                "Hot Score": round(outlier * views_per_day),
                "URL": f"https://www.youtube.com/watch?v={vid}",
            }
        progress.progress(i / len(keywords))
    return list(rows.values())


# ---------------- Fetch ----------------
if st.button("Fetch Data", type="primary"):
    if not api_key:
        st.error("Pehle YouTube API key do.")
        st.stop()

    keywords = [k.strip() for k in topic_input.split(",") if k.strip()]
    if use_default:
        keywords += [k for k in DEFAULT_KEYWORDS if k not in keywords]
    if not keywords:
        st.warning("Kam az kam ek topic likho ya default keywords select karo.")
        st.stop()

    try:
        with st.spinner("Data fetch ho raha hai..."):
            st.session_state["results"] = fetch_all(keywords, days, max_subs, max_results, api_key)
    except Exception as e:
        st.error(f"Error: {e}")
        st.stop()

# ---------------- Display (session_state se, taake filters change par data na jaye) ----------------
results = st.session_state.get("results")

if results is None:
    st.info("Topic likho aur 'Fetch Data' dabao.")
elif not results:
    st.warning("Koi result nahi mila. Max subscribers ya days barha kar dekho.")
else:
    df = pd.DataFrame(results)

    st.subheader("Filters")
    f1, f2, f3 = st.columns(3)
    min_outlier = f1.slider("Minimum Outlier Score (x)", 0, 100, 5)
    sort_by = f2.selectbox("Sort by", ["Outlier Score", "Hot Score", "Views/Day", "Views"])
    kw_filter = f3.multiselect("Keyword filter", sorted(df["Keyword"].unique()))

    fdf = df[df["Outlier Score"] >= min_outlier]
    if kw_filter:
        fdf = fdf[fdf["Keyword"].isin(kw_filter)]
    fdf = fdf.sort_values(sort_by, ascending=False).reset_index(drop=True)

    tab1, tab2, tab3 = st.tabs(["🏆 Winning Videos", "📊 Best Topics", "📈 Chart"])

    # --- Tab 1: ranked videos ---
    with tab1:
        st.write(f"**{len(fdf)}** videos mili (outlier >= {min_outlier}x)")
        st.dataframe(
            fdf,
            column_config={
                "URL": st.column_config.LinkColumn("URL", display_text="Watch"),
                "Views": st.column_config.NumberColumn(format="%d"),
                "Subscribers": st.column_config.NumberColumn(format="%d"),
            },
            use_container_width=True,
            hide_index=True,
        )
        st.download_button(
            "Download CSV",
            fdf.to_csv(index=False).encode("utf-8"),
            file_name=f"outliers_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv",
        )

    # --- Tab 2: keyword ranking ---
    with tab2:
        if fdf.empty:
            st.info("Filter ke baad koi video nahi bachi.")
        else:
            kw = (
                fdf.groupby("Keyword")
                .agg(
                    Videos=("Title", "count"),
                    Median_Outlier=("Outlier Score", "median"),
                    Avg_Outlier=("Outlier Score", "mean"),
                    Max_Outlier=("Outlier Score", "max"),
                    Avg_Views_Per_Day=("Views/Day", "mean"),
                )
                .round(1)
                .sort_values("Median_Outlier", ascending=False)
                .reset_index()
            )
            st.write("Jis keyword ka **Median Outlier** zyada ho, us topic par video banana behtar hai.")
            st.dataframe(kw, use_container_width=True, hide_index=True)
            st.bar_chart(kw.set_index("Keyword")["Median_Outlier"])

    # --- Tab 3: scatter ---
    with tab3:
        if fdf.empty:
            st.info("Filter ke baad koi video nahi bachi.")
        else:
            st.write("Upar-left (kam subscribers, zyada views) wali videos sabse best hain.")
            st.scatter_chart(fdf, x="Subscribers", y="Views", color="Keyword")
