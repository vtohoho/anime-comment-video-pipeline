from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import load_yaml, read_json, write_json


CHAPTERS = [
    ("intro", "導入・ネタバレ警告", 30),
    ("summary", "今回の話の概要", 60),
    ("positive", "Redditで比較的多く見られた反応", 150),
    ("divided", "評価が分かれたポイント", 90),
    ("details", "演出・キャラクター・伏線", 120),
    ("outlook", "次回予想と投稿者の整理", 105),
    ("closing", "まとめ", 45),
]


def _category_map(analysis: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["category"]: row for row in analysis.get("categories", [])}


def _sources(categories: dict[str, dict[str, Any]], names: list[str]) -> list[str]:
    result: list[str] = []
    for name in names:
        result.extend(categories.get(name, {}).get("representative_comment_ids", []))
    return list(dict.fromkeys(result))


def _opinion_sentence(categories: dict[str, dict[str, Any]], name: str) -> str:
    row = categories.get(name)
    if not row:
        return f"{name}については、今回の取得範囲から確かな傾向をまとめられるだけの具体的なコメントがありませんでした。"
    return (
        f"{name}では、今回取得して採用したコメント内でおよそ{row['approximate_count_in_collected_comments']}件の関連意見を確認しました。"
        f"整理すると、{row['summary']}これはReddit全体の割合ではなく、今回確認できた範囲だけの件数です。"
    )


def generate_script(config: dict[str, Any], root: Path, demo: bool = False) -> tuple[Path, Path]:
    facts = load_yaml(root / "episode_facts.yaml")
    if config["script"].get("require_reviewed_episode_facts", True) and not facts.get("reviewed") and not demo:
        raise RuntimeError("episode_facts.yaml is not reviewed; refusing to generate factual narration")
    analysis = read_json(root / config["paths"]["processed_dir"] / "analysis.json")
    categories = _category_map(analysis)
    p = config["project"]
    target = round(float(config["script"]["target_minutes"]) * int(config["script"]["japanese_chars_per_minute"]))
    target = max(int(config["script"]["min_characters"]), min(int(config["script"]["max_characters"]), target))
    mode_warning = "これは合成コメントによるデモです。公開用の分析ではありません。" if demo else ""

    paragraphs: list[dict[str, Any]] = []
    def add(chapter: str, kind: str, text: str, source_ids: list[str] | None = None) -> None:
        paragraphs.append({"id": f"p{len(paragraphs)+1:03d}", "chapter": chapter, "claim_type": kind, "text": text, "source_ids": source_ids or []})

    add("intro", "本編事実", f"今回は『{p['title']}』第{p['episode_number']}話「{p['episode_title']}」について整理します。{mode_warning}")
    add("intro", "本編事実", f"ここからは{p['spoiler_limit']}の内容に触れます。原作の先の展開に触れるコメントは分析から除外しています。")
    add("intro", "投稿者考察", "コメントをそのまま読み上げるのではなく、複数の意見を論点ごとに要約し、賛否と根拠の強さを分けて見ていきます。")

    if facts.get("reviewed"):
        for fact in facts.get("facts", []):
            add("summary", "本編事実", str(fact["text"]))
    else:
        add("summary", "本編事実", "デモでは本編の出来事を入力していません。そのため、ここでは存在しないあらすじを補わず、概要欄の構造だけを検証します。")
    add("summary", "投稿者考察", "実運用では、本編を視聴した担当者が確認済み事実を専用ファイルへ記入し、その範囲だけから概要を作ります。Redditの記憶や推測を本編の事実として混ぜないためです。")

    positive_sources = _sources(categories, ["全体評価", "キャラクター", "作画・映像", "音楽・声優"])
    add("positive", "Reddit意見", "今回確認したスレッドで比較的多く見られたのは、作品を一言で持ち上げる反応より、どの要素が効いたかを説明する意見でした。", positive_sources)
    for name in ("全体評価", "キャラクター", "作画・映像", "音楽・声優"):
        add("positive", "Reddit意見", _opinion_sentence(categories, name), _sources(categories, [name]))
    add("positive", "投稿者考察", "スコアの高い短文だけを並べると賛否の理由が消えます。そこで、長さ、理由の有無、具体性を合わせて代表例を選び、似た意見は一つの論点へまとめました。")

    divided_sources = _sources(categories, ["否定的意見", "ストーリー", "演出"])
    add("divided", "Reddit意見", "一部では異なる見方もありました。特にテンポや説明の置き方は、同じ箇所を丁寧と見るか、遅い・分かりにくいと見るかで評価が分かれています。", divided_sources)
    add("divided", "Reddit意見", _opinion_sentence(categories, "否定的意見"), _sources(categories, ["否定的意見"]))
    add("divided", "投稿者考察", "この違いは、速い展開を期待する視聴者と、人物の反応を追う時間を重視する視聴者の優先順位の差として整理できます。ただし、これは投稿者による整理であり、コメント投稿者全員の意図を断定するものではありません。")

    detail_sources = _sources(categories, ["演出", "キャラクター", "伏線・考察", "作画・映像"])
    add("details", "Reddit意見", _opinion_sentence(categories, "演出"), _sources(categories, ["演出"]))
    add("details", "Reddit意見", _opinion_sentence(categories, "キャラクター"), _sources(categories, ["キャラクター"]))
    add("details", "Reddit意見", _opinion_sentence(categories, "伏線・考察"), _sources(categories, ["伏線・考察"]))
    add("details", "未確認推測", "繰り返される構図や言葉が伏線ではないかという読みはありましたが、第2話だけで確定できる事実とは扱いません。画面上でも『未確認の推測』として表示します。", detail_sources)
    add("details", "投稿者考察", "注目したいのは、派手さの有無だけではなく、人物同士の距離、視線、沈黙、音の入り方が、その場の関係をどう見せているかです。実運用では各指摘を本編で再確認し、確認できない指摘は削除します。")

    next_sources = _sources(categories, ["次回予想", "ストーリー"])
    add("outlook", "Reddit意見", _opinion_sentence(categories, "次回予想"), _sources(categories, ["次回予想"]))
    add("outlook", "未確認推測", "次回に何が起きるかは未確認です。今回のコメントから言えるのは、視聴者が人物関係と物語上の問いのどちらに比重が置かれるかを気にしていた、という範囲に限られます。", next_sources)
    add("outlook", "投稿者考察", "投稿者としては、今回評価された細かな人物描写が次の状況でも一貫して機能するか、そして意見が分かれた説明のテンポがどう調整されるかを見届けたいところです。これは先の情報に基づく予告ではなく、第2話までの論点から組み立てた観察項目です。")
    add("outlook", "投稿者考察", "コメント数の多さと意見の正しさは同じではありません。少数意見でも具体的な根拠があれば残し、逆に高スコアでも短い反応だけなら中心材料にしない、という基準を今後も維持します。")

    add("closing", "投稿者考察", "まとめると、今回確認した範囲では、人物の見せ方や演出を評価する声がある一方、テンポや説明には異なる受け止めもありました。どちらかを海外の総意とせず、論点として並べることが大切です。")
    add("closing", "本編事実", f"以上、『{p['title']}』第{p['episode_number']}話の感想整理でした。参照したスレッドと取得日時は概要欄に記録します。")

    fillers = [
        ("positive", "投稿者考察", "また、親コメントと返信の関係を残しているため、単独の一文だけでは分からない同意や反論の流れも確認できます。分析結果の代表IDから元データへ戻れるので、要約が元の趣旨から離れていないかを人が点検できます。"),
        ("divided", "投稿者考察", "賛成と反対を同じ数に見せるための人工的な均衡は取りません。取得範囲に偏りがあれば、その偏り自体を件数と信頼度に反映し、材料が足りない分類は『確認できなかった』と明示します。"),
        ("details", "投稿者考察", "原作比較は特に注意が必要です。アニメ第2話の範囲を越える可能性がある語を機械的に候補除外し、最後は人が確認します。先の展開を知っていることを前提にした考察は、この動画の材料には含めません。"),
        ("outlook", "投稿者考察", "次回予想も、出来事を言い当てることが目的ではありません。今回提示された対立や関係がどんな観点で見られていたかを整理し、次に確認したい問いへ変換することで、未確認情報との境界を保ちます。"),
        ("closing", "投稿者考察", "この動画のグラフは採用コメント内の分類件数を示すだけで、作品全体の人気や国別評価を示す統計ではありません。参照範囲と除外基準を概要欄に残し、後から同じ判断を追跡できるようにします。"),
    ]
    index = 0
    while sum(len(row["text"]) for row in paragraphs) < target - 140:
        chapter, kind, text = fillers[index % len(fillers)]
        add(chapter, kind, text)
        index += 1
    total_chars = sum(len(row["text"]) for row in paragraphs)
    payload = {
        "project": p, "demo": demo, "target_characters": target,
        "actual_characters": total_chars, "chapters": [
            {"id": cid, "title": title, "target_seconds": seconds} for cid, title, seconds in CHAPTERS
        ], "paragraphs": paragraphs,
    }
    out_dir = root / config["paths"]["output_dir"] / "script"
    json_path = out_dir / "script.json"
    md_path = out_dir / "script.md"
    write_json(json_path, payload)
    lines = [f"# {p['title']} 第{p['episode_number']}話 感想・考察台本", "", f"文字数: {total_chars} / 目標: {target}", ""]
    for cid, title, _ in CHAPTERS:
        lines.extend([f"## {title}", ""])
        for row in [r for r in paragraphs if r["chapter"] == cid]:
            source_text = ", ".join(row["source_ids"]) or "なし"
            lines.extend([f"<!-- id={row['id']} type={row['claim_type']} source_ids={source_text} -->", f"【{row['claim_type']}】{row['text']}", ""])
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path
