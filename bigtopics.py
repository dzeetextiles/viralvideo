import os
import re
import string
import time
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
        err = data["error"]
        reasons = [e.get("reason") for e in err.get("errors", [])]
        if "quotaExceeded" in reasons or "dailyLimitExceeded" in reasons:
            raise RuntimeError(
                "Aaj ka YouTube API quota khatam ho gaya. Ye Pakistan time ke mutabiq "
                "dopahar 12-1 baje (Pacific midnight) reset hota hai. Tab tak naya API key/project "
                "use karo ya intezar karo."
            )
        raise RuntimeError(err.get("message", "YouTube API error"))
    # session ka andaza: search = 100 units, baaki calls = 1 unit
    st.session_state["quota_used"] = st.session_state.get("quota_used", 0) + (100 if url == SEARCH_URL else 1)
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


def render(rows, prefix, default_min, default_sort="Outlier Score"):
    df = pd.DataFrame(rows)

    f1, f2, f3 = st.columns(3)
    min_outlier = f1.slider("Minimum Outlier Score (x)", 0, 100, default_min, key=prefix + "min")
    sort_opts = ["Outlier Score", "Hot Score", "Views/Day", "Views"]
    sort_by = f2.selectbox("Sort by", sort_opts, index=sort_opts.index(default_sort), key=prefix + "sort")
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


AUTOCOMPLETE_URL = "https://suggestqueries.google.com/complete/search"


def autocomplete(q, lang="en"):
    """YouTube search-box suggestions (unofficial, free, API quota nahi lagta)."""
    try:
        r = requests.get(
            AUTOCOMPLETE_URL,
            params={"client": "firefox", "ds": "yt", "q": q, "hl": lang},
            timeout=10,
        )
        return r.json()[1]
    except Exception:
        return []


def claude_analyze(rows, anthropic_key):
    """Optional: top viral videos ko Claude se analyze karwana (Anthropic API key chahiye)."""
    lines = "\n".join(
        f"- {r['Title']} | {r['Views']:,} views | {r['Subscribers']:,} subs | "
        f"{r['Outlier Score']}x | {r['Age (days)']} din | {r['Group']}"
        for r in rows
    )
    prompt = (
        "Ye YouTube videos pichhle 3 din mein choti channels par viral hui hain:\n" + lines +
        "\n\nMere liye Roman Urdu mein bataiye:\n"
        "1) Inke 4-5 common patterns (topic, angle, title ka andaz).\n"
        "2) 5 NAYE original video ideas, har ke liye 2 title options.\n"
        "3) Har idea kyun chal sakta hai (ek line).\n"
        "Ideas original hon: kisi ki kahani, script ya title copy na ho. "
        "Agar koi topic medical/financial/legal ho to ehtiyat ka note bhi likhein."
    )
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": anthropic_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": "claude-sonnet-5-5", "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}]},
        timeout=90,
    )
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", "Anthropic API error"))
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


# ---------------- App ----------------
st.set_page_config(page_title="YouTube Viral Finder", layout="wide")
st.title("YouTube Viral Finder")

with st.sidebar:
    mode = st.radio("Mode", ["🔍 Topic Search", "🧭 Discover (bas click karo)", "💎 Gold Finder (50x+ auto)", "🔎 Search Demand (log kya search karte hain)", "🌍 Auto Country Scan (bina keyword)", "🚀 Viral Last 3 Days (auto suggest)"])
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
elif mode.startswith("🧭"):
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


# ======== MODE 3: Gold Finder (50x+ auto) ========
elif mode.startswith("💎"):
    st.write("Bas button dabao: tool khud keywords scan karega aur sirf high-outlier (50x+) videos dikhayega.")
    GOLD_SEEDS = [
        "Reddit Cheating", "Reddit Update", "AITA Update", "Reddit Relationship Advice",
        "Surviving Infidelity", "True Cheating Story", "Open Marriage", "Reddit Marriage",
        "Exposed Wife", "Affair Relationship Stories",
    ]
    seeds_text = st.text_area(
        "Keywords (har line ya comma se alag, edit kar sakte ho):",
        value="\n".join(GOLD_SEEDS), height=170,
    )
    g1, g2, g3, g4 = st.columns(4)
    g_country = g1.selectbox("📍 Country", ["Any"] + list(COUNTRIES))
    min_out = g2.number_input("Min Outlier (x)", 10, 500, 50, step=10)
    min_views = g3.number_input("Min Views", 0, 1000000, 5000, step=1000)
    target = g4.number_input("Itni videos milne par ruk jao", 5, 100, 15)
    st.caption(
        "Min Views isliye hai ke 20 subs aur 1,000 views jaisi fluke videos 50x na ban jayen. "
        "Har keyword ~100 quota units leta hai; target poora hote hi scan ruk jata hai (quota bachta hai)."
    )

    if st.button("💎 Find 50x+ Videos", type="primary"):
        seeds = [k.strip() for k in re.split(r"[\n,]", seeds_text) if k.strip()]
        try:
            found, seen = {}, set()
            bar, status = st.progress(0.0), st.empty()
            for i, kw in enumerate(seeds, 1):
                status.write(f"Scanning: **{kw}** (ab tak mili: {len(found)})")
                params = {
                    "part": "snippet", "q": kw, "type": "video", "order": "viewCount",
                    "publishedAfter": start_date, "maxResults": 30, "key": api_key,
                }
                if g_country != "Any":
                    params["regionCode"] = COUNTRIES[g_country]
                ids = [v for v in search_ids(params) if v not in seen]
                seen.update(ids)
                for r in rows_from_ids({v: kw for v in ids}, api_key, max_subs):
                    if r["Outlier Score"] >= min_out and r["Views"] >= min_views:
                        found[r["URL"]] = r
                bar.progress(i / len(seeds))
                if len(found) >= target:
                    break
            status.empty()
            st.session_state["res_gold"] = list(found.values())
            st.session_state["gold_min"] = min(int(min_out), 500)
        except Exception as e:
            st.error(f"Error: {e}")

    res = st.session_state.get("res_gold")
    if res is not None:
        if res:
            st.success(f"{len(res)} gold videos mili!")
            render(res, "g_", st.session_state.get("gold_min", 50))
        else:
            st.warning(
                "Koi video nahi mili. Min Outlier 20x karo, Days barhao (sidebar), "
                "Max subscribers barhao, ya Min Views kam karo."
            )


# ======== MODE 4: Search Demand ========
elif mode.startswith("🔎"):
    st.write("Aise topics dhoondo jinhe log YouTube par sach mein search karte hain, phir check karo ke wahan jagah hai ya nahi.")
    st.caption(
        "Autocomplete wo phrases dikhata hai jo log YouTube ke search box mein asal mein type karte hain. "
        "Ye popularity ka achha andaza hai, lekin exact monthly search volume nahi (YouTube wo public nahi karta)."
    )
    seed = st.text_input("Seed topic:", placeholder="e.g. reddit mother in law")
    d1, d2 = st.columns(2)
    deep = d1.checkbox("Deep scan (seed + a-z, ~27 requests, free)", value=True)
    lang = d2.selectbox("Language", ["en", "ur", "hi"])

    if st.button("🔎 Find searched topics", type="primary"):
        seed = seed.strip()
        if not seed:
            st.warning("Pehle seed topic likho.")
        else:
            found = {}
            queries = [seed] + ([f"{seed} {c}" for c in string.ascii_lowercase] if deep else [])
            bar = st.progress(0.0)
            for i, q in enumerate(queries, 1):
                for rank, sug in enumerate(autocomplete(q, lang)):
                    d = found.setdefault(sug, {"Phrase": sug, "Demand Score": 0, "Appearances": 0})
                    d["Demand Score"] += max(10 - rank, 1)  # upar wali suggestion = zyada popular
                    d["Appearances"] += 1
                bar.progress(i / len(queries))
                time.sleep(0.1)
            df = pd.DataFrame(found.values())
            if df.empty:
                st.session_state["res_demand"] = df
            else:
                st.session_state["res_demand"] = df.sort_values("Demand Score", ascending=False).reset_index(drop=True)
            st.session_state.pop("res_comp", None)

    demand = st.session_state.get("res_demand")
    if demand is not None:
        if demand.empty:
            st.warning("Koi suggestion nahi mili. Seed badal kar ya Language change karke dekho.")
        else:
            st.subheader(f"{len(demand)} searched phrases")
            st.dataframe(demand, use_container_width=True, hide_index=True)

            st.subheader("Competition check")
            picks = st.multiselect(
                "Phrases chuno (har phrase = 100 quota units)",
                demand["Phrase"].tolist(),
                default=demand["Phrase"].tolist()[:5],
            )
            if st.button("Check competition"):
                try:
                    rows = []
                    for ph in picks:
                        ids = search_ids({
                            "part": "snippet", "q": ph, "type": "video", "order": "relevance",
                            "maxResults": 15, "key": api_key,
                        })
                        rows += rows_from_ids({v: ph for v in ids}, api_key)
                    st.session_state["res_comp"] = rows
                except Exception as e:
                    st.error(f"Error: {e}")

    comp = st.session_state.get("res_comp")
    if comp is not None:
        if not comp:
            st.warning("Competition data nahi mila.")
        else:
            cdf = pd.DataFrame(comp)
            cdf["Small"] = cdf["Subscribers"] < max_subs
            summ = (
                cdf.groupby("Group")
                .agg(
                    Top_Results=("Title", "count"),
                    Median_Views=("Views", "median"),
                    Small_Channels=("Small", "sum"),
                    Best_Small_Outlier=("Outlier Score", lambda x: x[cdf.loc[x.index, "Small"]].max() if cdf.loc[x.index, "Small"].any() else 0),
                )
                .reset_index()
                .rename(columns={"Group": "Phrase"})
            )

            def verdict(r):
                if r["Small_Channels"] >= 3 and r["Median_Views"] >= 10000:
                    return "🟢 Open: demand hai aur choti channels rank kar rahi hain"
                if r["Small_Channels"] >= 1:
                    return "🟡 Possible"
                return "🔴 Crowded: sirf bade channels"

            summ["Verdict"] = summ.apply(verdict, axis=1)
            summ = summ.sort_values(["Small_Channels", "Median_Views"], ascending=False)
            st.dataframe(summ, use_container_width=True, hide_index=True)
            st.write("**Search mein rank karne wali choti channels ki videos:**")
            st.dataframe(
                cdf[cdf["Small"]].sort_values("Outlier Score", ascending=False),
                column_config={"URL": st.column_config.LinkColumn("URL", display_text="Watch")},
                use_container_width=True, hide_index=True,
            )


# ======== MODE 5: Auto Country Scan (bina keyword) ========
elif mode.startswith("🌍"):
    st.write(
        "Koi keyword nahi: tool country aur category ke hisab se khud scan karega aur sirf wahi videos "
        "dikhayega jo aap ke criteria par poori utren. (Max subscribers aur Days sidebar se lagte hain.)"
    )
    a1, a2 = st.columns(2)
    sel_countries = a1.multiselect("📍 Countries", list(COUNTRIES), default=["USA", "UK"])
    sel_cats = a2.multiselect("🗂️ Categories (khali = koi category filter nahi)", list(CATEGORIES))

    b1, b2, b3, b4 = st.columns(4)
    a_out = b1.number_input("Min Outlier (x)", 1, 500, 10, key="a_out")
    a_views = b2.number_input("Min Views", 0, 1000000, 5000, step=1000, key="a_views")
    a_dur = b3.selectbox("Video length", ["Medium (4-20 min)", "Long (20+ min)", "Any"])
    a_lang = b4.selectbox("Language", ["Any", "en", "ur", "hi"])

    c1, c2 = st.columns(2)
    a_pages = c1.slider("Pages per scan (har page = 100 units)", 1, 3, 2)
    a_target = c2.number_input("Itni videos milne par ruk jao", 5, 200, 20, key="a_target")

    cats_list = sel_cats or [None]
    scans = len(sel_countries) * len(cats_list)
    st.caption(
        f"Zyada se zyada quota: {scans * a_pages * 100:,} units "
        f"({scans} scans x {a_pages} pages x 100). Target poora hote hi scan ruk jata hai."
    )

    if st.button("🌍 Auto Scan", type="primary"):
        if not sel_countries:
            st.warning("Kam az kam ek country chuno.")
        else:
            try:
                dur_map = {"Medium (4-20 min)": "medium", "Long (20+ min)": "long", "Any": None}
                found, seen = {}, set()
                combos = [(c, cat) for cat in cats_list for c in sel_countries]
                bar, status = st.progress(0.0), st.empty()
                for i, (c, cat) in enumerate(combos, 1):
                    status.write(f"Scanning: **{c} | {cat or 'All'}** (ab tak mili: {len(found)})")
                    params = {
                        "part": "snippet", "type": "video", "order": "viewCount",
                        "publishedAfter": start_date, "maxResults": 50,
                        "regionCode": COUNTRIES[c], "key": api_key,
                    }
                    if cat:
                        params["videoCategoryId"] = CATEGORIES[cat]
                    if dur_map[a_dur]:
                        params["videoDuration"] = dur_map[a_dur]
                    if a_lang != "Any":
                        params["relevanceLanguage"] = a_lang
                    ids = [v for v in search_ids(params, a_pages) if v not in seen]
                    seen.update(ids)
                    label = f"{c} | {cat or 'All'}"
                    for r in rows_from_ids({v: label for v in ids}, api_key, max_subs):
                        if r["Outlier Score"] >= a_out and r["Views"] >= a_views:
                            found[r["URL"]] = r
                    bar.progress(i / len(combos))
                    if len(found) >= a_target:
                        break
                status.empty()
                st.session_state["res_auto"] = list(found.values())
                st.session_state["auto_min"] = min(int(a_out), 500)
            except Exception as e:
                st.error(f"Error: {e}")

    res = st.session_state.get("res_auto")
    if res is not None:
        if res:
            st.success(f"{len(res)} videos mili jo aap ke criteria par poori utarti hain!")
            render(res, "a_", st.session_state.get("auto_min", 10))
        else:
            st.warning(
                "Koi video nahi mili. Min Outlier 5x karo, Days 30 karo, Max subscribers barhao, "
                "categories add karo, ya Video length 'Any' karo."
            )


# ======== MODE 6: Viral Last 3 Days (auto suggest) ========
else:
    st.write("Pichhle 3 din mein jo videos choti channels par viral ho rahi hain, tool khud dhoond kar suggest karega.")
    v1, v2 = st.columns(2)
    v_countries = v1.multiselect("📍 Countries", list(COUNTRIES), default=["USA"], key="v_countries")
    v_cats = v2.multiselect("🗂️ Categories (khali = sab)", list(CATEGORIES), key="v_cats")

    w1, w2, w3, w4 = st.columns(4)
    v_views = w1.number_input("Min Views", 0, 1000000, 3000, step=1000, key="v_views")
    v_out = w2.number_input("Min Outlier (x)", 1, 500, 5, key="v_out")
    v_dur = w3.selectbox("Video length", ["Any", "Medium (4-20 min)", "Long (20+ min)"], key="v_dur")
    v_lang = w4.selectbox("Language", ["Any", "en", "ur", "hi"], key="v_lang")

    x1, x2 = st.columns(2)
    v_pages = x1.slider("Pages per scan (har page = 100 units)", 1, 3, 2, key="v_pages")
    v_target = x2.number_input("Itni videos milne par ruk jao", 5, 100, 20, key="v_target")

    cats_list = v_cats or [None]
    scans = len(v_countries) * len(cats_list)
    st.caption(f"Zyada se zyada quota: {scans * v_pages * 100:,} units. Time window hamesha last 3 din hai (Max subscribers sidebar se).")

    if st.button("🚀 Find Viral (last 3 days)", type="primary"):
        if not v_countries:
            st.warning("Kam az kam ek country chuno.")
        else:
            try:
                start3 = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
                dur_map = {"Any": None, "Medium (4-20 min)": "medium", "Long (20+ min)": "long"}
                found, seen = {}, set()
                combos = [(c, cat) for cat in cats_list for c in v_countries]
                bar, status = st.progress(0.0), st.empty()
                for i, (c, cat) in enumerate(combos, 1):
                    status.write(f"Scanning: **{c} | {cat or 'All'}** (ab tak mili: {len(found)})")
                    params = {
                        "part": "snippet", "type": "video", "order": "viewCount",
                        "publishedAfter": start3, "maxResults": 50,
                        "regionCode": COUNTRIES[c], "key": api_key,
                    }
                    if cat:
                        params["videoCategoryId"] = CATEGORIES[cat]
                    if dur_map[v_dur]:
                        params["videoDuration"] = dur_map[v_dur]
                    if v_lang != "Any":
                        params["relevanceLanguage"] = v_lang
                    ids = [v for v in search_ids(params, v_pages) if v not in seen]
                    seen.update(ids)
                    label = f"{c} | {cat or 'All'}"
                    for r in rows_from_ids({v: label for v in ids}, api_key, max_subs):
                        if r["Outlier Score"] >= v_out and r["Views"] >= v_views:
                            found[r["URL"]] = r
                    bar.progress(i / len(combos))
                    if len(found) >= v_target:
                        break
                status.empty()
                st.session_state["res_viral"] = list(found.values())
                st.session_state["viral_min"] = min(int(v_out), 500)
                st.session_state.pop("ai_text", None)
            except Exception as e:
                st.error(f"Error: {e}")

    res = st.session_state.get("res_viral")
    if res is not None:
        if not res:
            st.warning(
                "Pichhle 3 din mein criteria par koi video nahi mili. Min Views 1,000 karo, "
                "Min Outlier 3x karo, Max subscribers barhao, ya mazeed countries/categories chuno."
            )
        else:
            st.success(f"{len(res)} videos pichhle 3 din mein viral hui hain.")

            # --- Auto suggestions (rule-based) ---
            top = sorted(res, key=lambda r: r["Hot Score"], reverse=True)[:10]
            st.subheader("🏆 Top Picks (sab se tez viral)")
            for n, r in enumerate(top, 1):
                title = r["Title"].replace("[", "(").replace("]", ")")
                st.markdown(
                    f"**{n}. [{title}]({r['URL']})**  \n"
                    f"{r['Tier']} | {r['Channel']} ({r['Subscribers']:,} subs) ne {r['Age (days)']} din mein "
                    f"**{r['Views']:,} views** liye ({r['Views/Day']:,}/din, {r['Outlier Score']}x) | {r['Group']}"
                )

            st.subheader("💡 In 3 dinon ke trending words/phrases")
            w, p = top_words([r["Title"] for r in res])
            tc1, tc2 = st.columns(2)
            tc1.dataframe(w, use_container_width=True, hide_index=True)
            tc2.dataframe(p, use_container_width=True, hide_index=True)
            st.caption("Phrases mil jayein to unhe 'Search Demand' mode mein check karo ke log search karte hain ya nahi.")

            # --- Optional AI analysis ---
            st.subheader("🤖 AI Analysis (optional)")
            ant_key = os.getenv("ANTHROPIC_API_KEY", "") or st.text_input(
                "Anthropic API key (sirf AI analysis ke liye)", type="password", key="ant_key"
            )
            if st.button("🤖 AI se patterns aur naye ideas batao"):
                if not ant_key:
                    st.warning("Anthropic API key do.")
                else:
                    try:
                        with st.spinner("AI analysis ho raha hai..."):
                            st.session_state["ai_text"] = claude_analyze(top, ant_key)
                    except Exception as e:
                        st.error(f"AI error: {e}")
            if st.session_state.get("ai_text"):
                st.markdown(st.session_state["ai_text"])

            st.subheader("📋 Poori list aur filters")
            render(res, "v_", st.session_state.get("viral_min", 5), default_sort="Hot Score")


st.sidebar.caption(f"Is session ka andaza: ~{st.session_state.get('quota_used', 0):,} / 10,000 units (daily limit)")
