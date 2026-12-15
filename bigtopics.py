import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests
import streamlit as st

# ---------------- Config ----------------
BASE = "https://www.googleapis.com/youtube/v3/"
SEARCH_URL, VIDEO_URL, CHANNEL_URL = BASE + "search", BASE + "videos", BASE + "channels"

COUNTRIES = {
    "Pakistan": "PK", "India": "IN", "USA": "US", "UK": "GB", "Canada": "CA",
    "Australia": "AU", "UAE": "AE", "Saudi Arabia": "SA", "Bangladesh": "BD",
    "Philippines": "PH", "Nigeria": "NG", "Germany": "DE", "Brazil": "BR",
}

CATEGORIES = {
    "Film & Animation": "1", "Autos": "2", "Music": "10", "Pets & Animals": "15",
    "Sports": "17", "Travel": "19", "Gaming": "20", "People & Blogs": "22",
    "Comedy": "23", "Entertainment": "24", "News & Politics": "25",
    "Howto & Style": "26", "Education": "27", "Science & Tech": "28",
}

# YouTube public videos ki audience age nahi batata (wo sirf channel owner ko
# Analytics mein dikhti hai). Ye sirf PROXY hai: us age group ke common keywords.
AUDIENCES = {
    "Any": [],
    "Teens (13-17)": ["high school", "teen", "school drama"],
    "Young Adults (18-34)": ["college", "dating", "first job", "roommate"],
    "Adults (35-54)": ["marriage", "parenting", "divorce", "career"],
    "Seniors (55+)": ["retirement", "grandparents", "after 50", "health"],
}

STOP = set(
    "the and for with that this from have has had was were are you your his her she him they "
    "them their what when who how why not but all just did does will would can could about "
    "after before over into than then there here very more most new official video full part "
    "episode its our out get got one two".split()
)


# ---------------- Helpers ----------------
def get_api_key():
    key = os.getenv("YOUTUBE_API_KEY", "")
    if not key:
        try:
            key = st.secrets["YOUTUBE_API_KEY"]
        except Exception:
            key = ""
    return key


def yt_get(url, params):
    data = requests.get(url, params=params, timeout=20).json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", "YouTube API error"))
    return data


def chunks(lst, n=50):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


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


def rows_from_ids(labels, api_key, max_subs=None):
    """labels: {video_id: group_label}. Video + channel stats la kar rows banata hai."""
    now = datetime.now(timezone.utc)
    rows = []
    for chunk in chunks(list(labels)):
        vitems = yt_get(VIDEO_URL, {
            "part": "snippet,statistics", "id": ",".join(chunk), "key": api_key,
        }).get("items", [])

        ch_ids = list({v["snippet"]["channelId"] for v in vitems})
        ch_stats = {}
        for cchunk in chunks(ch_ids):
            cdata = yt_get(CHANNEL_URL, {
                "part": "statistics", "id": ",".join(cchunk), "key": api_key,
            })
            ch_stats.update({c["id"]: c["statistics"] for c in cdata.get("items", [])})

        for v in vitems:
            sn = v["snippet"]
            cs = ch_stats.get(sn["channelId"], {})
            if cs.get("hiddenSubscriberCount") or not cs:
                continue
            views = int(v["statistics"].get("viewCount", 0))
            subs = int(cs.get("subscriberCount", 0))
            if max_subs is not None and subs >= max_subs:
                continue
            age = max((now - parse_date(sn["publishedAt"])).total_seconds() / 86400, 0.5)
            outlier = views / max(subs, 1)
            vpd = views / age
            rows.append({
                "Group": labels[v["id"]],
                "Title": sn.get("title", "N/A"),
                "Channel": sn.get("channelTitle", "N/A"),
                "Views": views,
                "Subscribers": subs,
                "Outlier Score": round(outlier, 1),
                "Tier": tier(outlier),
                "Age (days)": round(age, 1),
                "Views/Day": round(vpd),
                "Hot Score": round(outlier * vpd),
                "URL": f"https://www.youtube.com/watch?v={v['id']}",
            })
    return rows


def search_ids(params, pages=1):
    ids, token = [], None
    for _ in range(pages):
        p = dict(params)
        if token:
            p["pageToken"] = token
        data = yt_get(SEARCH_URL, p)
        ids += [i["id"]["videoId"] for i in data.get("items", []) if i.get("id", {}).get("videoId")]
        token = data.get("nextPageToken")
        if not token:
            break
    return ids


def top_words(titles, n=20):
    words_all, phrases = Counter(), Counter()
    for t in titles:
        words = [w for w in re.findall(r"\w{3,}", t.lower()) if w not in STOP and not w.isdigit()]
        words_all.update(set(words))
        phrases.update({f"{a} {b}" for a, b in zip(words, words[1:])})
    w = pd.DataFrame(words_all.most_common(n), columns=["Word", "Videos"])
    p = pd.DataFrame([x for x in phrases.most_common(n) if x[1] > 1], columns=["Phrase", "Videos"])
    return w, p


def render(rows, prefix, default_min):
    df = pd.DataFrame(rows)

    f1, f2, f3 = st.columns(3)
    min_outlier = f1.slider("Minimum Outlier Score (x)", 0, 100, default_min, key=prefix + "min")
    sort_by = f2.selectbox("Sort by", ["Outlier Score", "Hot Score", "Views/Day", "Views"], key=prefix + "sort")
    groups = f3.multiselect("Group filter", sorted(df["Group"].unique()), key=prefix + "grp")

    fdf = df[df["Outlier Score"] >= min_outlier]
    if groups:
        fdf = fdf[fdf["Group"].isin(groups)]
    fdf = fdf.sort_values(sort_by, ascending=False).reset_index(drop=True)

    t1, t2, t3, t4 = st.tabs(["🏆 Videos", "📊 Best Groups", "💡 Hot Words", "📈 Chart"])

    with t1:
        st.write(f"**{len(fdf)}** videos (outlier >= {min_outlier}x)")
        st.dataframe(
            fdf,
            column_config={"URL": st.column_config.LinkColumn("URL", display_text="Watch")},
            use_container_width=True, hide_index=True,
        )
        st.download_button(
            "Download CSV", fdf.to_csv(index=False).encode("utf-8"),
            file_name=f"results_{datetime.now():%Y%m%d_%H%M}.csv", mime="text/csv",
            key=prefix + "csv",
        )

    with t2:
        if fdf.empty:
            st.info("Filter ke baad koi video nahi bachi.")
        else:
            g = (
                fdf.groupby("Group")
                .agg(Videos=("Title", "count"), Median_Outlier=("Outlier Score", "median"),
                     Max_Outlier=("Outlier Score", "max"), Avg_Views_Per_Day=("Views/Day", "mean"))
                .round(1).sort_values("Median_Outlier", ascending=False).reset_index()
            )
            st.dataframe(g, use_container_width=True, hide_index=True)
            st.bar_chart(g.set_index("Group")["Median_Outlier"])

    with t3:
        if fdf.empty:
            st.info("Filter ke baad koi video nahi bachi.")
        else:
            st.write("Viral titles ke common words/phrases. Inhe 'Topic Search' mein daal kar naye ideas dhoondo.")
            w, p = top_words(fdf["Title"].tolist())
            c1, c2 = st.columns(2)
            c1.dataframe(w, use_container_width=True, hide_index=True)
            c2.dataframe(p, use_container_width=True, hide_index=True)

    with t4:
        if fdf.empty:
            st.info("Filter ke baad koi video nahi bachi.")
        else:
            st.write("Upar-left (kam subscribers, zyada views) wali videos sabse best hain.")
            st.scatter_chart(fdf, x="Subscribers", y="Views", color="Group")


# ---------------- App ----------------
st.set_page_config(page_title="YouTube Viral Finder", layout="wide")
st.title("YouTube Viral Finder")

with st.sidebar:
    mode = st.radio("Mode", ["🔍 Topic Search", "🧭 Discover (bas click karo)"])
    st.header("Settings")
    api_key = get_api_key() or st.text_input("YouTube API Key", type="password")
    days = st.number_input("Days to search (1-30):", min_value=1, max_value=30, value=7)
    max_subs = st.number_input("Max subscribers (small channels)", min_value=100, value=5000, step=500)

if not api_key:
    st.info("Sidebar mein YouTube API key do (ya YOUTUBE_API_KEY environment variable set karo).")
    st.stop()

start_date = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")

# ======== MODE 1: Topic Search ========
if mode.startswith("🔍"):
    topic_input = st.text_input(
        "Topic / Category likho (multiple topics comma se alag karo):",
        placeholder="e.g. Reddit Cheating, AITA Update, Open Marriage",
    )
    per_kw = st.slider("Videos per keyword", 5, 50, 15)

    if st.button("Fetch Data", type="primary"):
        keywords = [k.strip() for k in topic_input.split(",") if k.strip()]
        if not keywords:
            st.warning("Kam az kam ek topic likho.")
        else:
            try:
                labels = {}
                bar = st.progress(0.0)
                for i, kw in enumerate(keywords, 1):
                    ids = search_ids({
                        "part": "snippet", "q": kw, "type": "video", "order": "viewCount",
                        "publishedAfter": start_date, "maxResults": per_kw, "key": api_key,
                    })
                    for vid in ids:
                        labels.setdefault(vid, kw)
                    bar.progress(i / len(keywords))
                st.session_state["res_topic"] = rows_from_ids(labels, api_key, max_subs)
            except Exception as e:
                st.error(f"Error: {e}")

    if st.session_state.get("res_topic") is not None:
        if st.session_state["res_topic"]:
            render(st.session_state["res_topic"], "t_", 5)
        else:
            st.warning("Koi result nahi mila. Max subscribers ya days barha kar dekho.")

# ======== MODE 2: Discover ========
else:
    st.write("Topic samajh nahi aa raha? Location, category aur audience chuno, phir button dabao.")
    c1, c2, c3 = st.columns(3)
    country = c1.selectbox("📍 Country / Location", list(COUNTRIES))
    cat_name = c2.selectbox("🗂️ Category", ["All categories (scan)"] + list(CATEGORIES))
    aud = c3.selectbox("👥 Audience (age proxy)", list(AUDIENCES))
    pages = st.slider("Rising search depth (pages, har page = 100 quota units)", 1, 3, 2)
    region = COUNTRIES[country]
    all_cats = cat_name.startswith("All")

    b1, b2 = st.columns(2)

    if b1.button("🔥 Trending Now (sasta: ~1 unit/category)", use_container_width=True):
        try:
            labels, skipped = {}, 0
            cats = list(CATEGORIES) if all_cats else [cat_name]
            bar = st.progress(0.0)
            for i, name in enumerate(cats, 1):
                try:
                    data = yt_get(VIDEO_URL, {
                        "part": "id", "chart": "mostPopular", "maxResults": 25,
                        "regionCode": region, "videoCategoryId": CATEGORIES[name], "key": api_key,
                    })
                    for it in data.get("items", []):
                        labels.setdefault(it["id"], name)
                except Exception:
                    skipped += 1  # kuch categories mein trending chart available nahi hota
                bar.progress(i / len(cats))
            if skipped:
                st.caption(f"{skipped} categories mein trending chart available nahi tha (skip).")
            st.session_state["res_disc"] = rows_from_ids(labels, api_key)  # trending: subs filter nahi
            st.session_state["disc_kind"] = "trending"
        except Exception as e:
            st.error(f"Error: {e}")

    if b2.button("🌱 Rising Small Channels (100 units/page)", use_container_width=True):
        try:
            params = {
                "part": "snippet", "type": "video", "order": "viewCount",
                "publishedAfter": start_date, "maxResults": 50,
                "regionCode": region, "key": api_key,
            }
            if AUDIENCES[aud]:
                params["q"] = " | ".join(AUDIENCES[aud])
            if not all_cats:
                params["videoCategoryId"] = CATEGORIES[cat_name]
            label = "All categories" if all_cats else cat_name
            if aud != "Any":
                label += f" | {aud}"
            labels = {vid: label for vid in search_ids(params, pages)}
            st.session_state["res_disc"] = rows_from_ids(labels, api_key, max_subs)
            st.session_state["disc_kind"] = "rising"
        except Exception as e:
            st.error(f"Error: {e}")

    st.caption(
        "Trending = us country mein abhi sabse zyada dekhi ja rahi videos (aksar bade channels, "
        "lekin topic ideas ke liye best). Rising = choti channels ki viral videos (asli opportunity). "
        "Audience filter sirf Rising par lagta hai."
    )

    res = st.session_state.get("res_disc")
    if res is not None:
        if res:
            kind = st.session_state.get("disc_kind")
            render(res, "d_", 5 if kind == "rising" else 0)
        else:
            st.warning("Koi result nahi mila. Days/Max subscribers barha kar ya category badal kar dekho.")
