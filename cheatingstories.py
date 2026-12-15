import os
import requests
import streamlit as st
from datetime import datetime, timedelta, timezone

# ---------------- Config ----------------
YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEO_URL = "https://www.googleapis.com/youtube/v3/videos"
YOUTUBE_CHANNEL_URL = "https://www.googleapis.com/youtube/v3/channels"

# API key ko code mein mat likho. Pehle environment variable / secrets se lo,
# warna sidebar mein se input lo.
def get_api_key():
    key = os.getenv("AIzaSyCQm7G7FkJO8rHcvHGFKOGJI__7rOGFyUU", "")
    if not key:
        try:
            key = st.secrets["AIzaSyCQm7G7FkJO8rHcvHGFKOGJI__7rOGFyUU"]
        except Exception:
            key = ""
    return key

DEFAULT_KEYWORDS = [
    "Affair Relationship Stories", "Reddit Update", "Reddit Relationship Advice",
    "Reddit Cheating", "AITA Update", "Open Marriage", "Surviving Infidelity",
    "True Cheating Story", "Reddit Marriage", "Exposed Wife",
]

st.set_page_config(page_title="YouTube Viral Topics Tool", layout="wide")
st.title("YouTube Viral Topics Tool")

# ---------------- Sidebar ----------------
with st.sidebar:
    st.header("Settings")
    api_key = get_api_key() or st.text_input("YouTube API Key", type="password")
    days = st.number_input("Days to search (1-30):", min_value=1, max_value=30, value=5)
    max_subs = st.number_input("Max subscribers", min_value=100, value=3000, step=500)
    max_results = st.slider("Videos per keyword", 5, 50, 10)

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


def search_keyword(keyword, start_date, api_key, max_results):
    data = yt_get(YOUTUBE_SEARCH_URL, {
        "part": "snippet",
        "q": keyword,
        "type": "video",
        "order": "viewCount",
        "publishedAfter": start_date,
        "maxResults": max_results,
        "key": api_key,
    })
    return data.get("items", [])


# ---------------- Fetch ----------------
if st.button("Fetch Data"):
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
        start_date = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")
        all_results = {}  # video_id -> result (duplicates khud hat jayenge)

        progress = st.progress(0.0)
        for i, keyword in enumerate(keywords, start=1):
            st.write(f"Searching: **{keyword}**")
            videos = search_keyword(keyword, start_date, api_key, max_results)

            if not videos:
                st.warning(f"No videos found for: {keyword}")
                progress.progress(i / len(keywords))
                continue

            video_ids = [v["id"]["videoId"] for v in videos if v.get("id", {}).get("videoId")]
            channel_ids = list({v["snippet"]["channelId"] for v in videos if "snippet" in v})

            # Video stats (id se map karo)
            stats_data = yt_get(YOUTUBE_VIDEO_URL, {
                "part": "statistics", "id": ",".join(video_ids), "key": api_key,
            })
            video_stats = {v["id"]: v["statistics"] for v in stats_data.get("items", [])}

            # Channel stats (id se map karo)
            channel_data = yt_get(YOUTUBE_CHANNEL_URL, {
                "part": "statistics", "id": ",".join(channel_ids), "key": api_key,
            })
            channel_stats = {c["id"]: c["statistics"] for c in channel_data.get("items", [])}

            for video in videos:
                vid = video.get("id", {}).get("videoId")
                if not vid or vid in all_results:
                    continue
                snippet = video["snippet"]
                ch_id = snippet.get("channelId")
                v_stat = video_stats.get(vid, {})
                c_stat = channel_stats.get(ch_id, {})

                # Hidden subscriber count wale channels skip
                if c_stat.get("hiddenSubscriberCount"):
                    continue

                views = int(v_stat.get("viewCount", 0))
                subs = int(c_stat.get("subscriberCount", 0))

                if subs < max_subs:
                    all_results[vid] = {
                        "Keyword": keyword,
                        "Title": snippet.get("title", "N/A"),
                        "Channel": snippet.get("channelTitle", "N/A"),
                        "Description": snippet.get("description", "")[:200],
                        "URL": f"https://www.youtube.com/watch?v={vid}",
                        "Views": views,
                        "Subscribers": subs,
                    }
            progress.progress(i / len(keywords))

        results = sorted(all_results.values(), key=lambda x: x["Views"], reverse=True)

        if results:
            st.success(f"{len(results)} videos mili (channels < {max_subs} subscribers)")
            st.dataframe(
                results,
                column_config={"URL": st.column_config.LinkColumn("URL")},
                use_container_width=True,
            )
            st.divider()
            for r in results:
                st.markdown(
                    f"**{r['Title']}**  \n"
                    f"Keyword: {r['Keyword']} | Channel: {r['Channel']}  \n"
                    f"Views: {r['Views']:,} | Subscribers: {r['Subscribers']:,}  \n"
                    f"[Watch Video]({r['URL']})"
                )
                st.write("---")
        else:
            st.warning(f"Koi result nahi mila (channels < {max_subs} subscribers).")

    except Exception as e:
        st.error(f"Error: {e}")
