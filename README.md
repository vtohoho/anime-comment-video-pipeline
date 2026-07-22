# Reddit anime reaction video pipeline

Redditの公式APIで取得した複数スレッドを、出典IDを保ったまま安全に整理し、
日本語の台本、VOICEVOX音声、SRT字幕、権利安全な1920x1080動画、YouTube概要欄、
QAレポートへ変換する半自動パイプラインです。

初期ターゲットは次の作品・話数です。

- ふつつかな悪女ではございますが ～雛宮蝶鼠とりかえ伝～
- 第2話「ここで、暮らすのですか？」

## 安全上の境界

- Reddit本文は内部処理用JSONにのみ保持し、動画と台本では原則として要約を使います。
- 実データの台本生成前に `episode_facts.yaml` の人手確認が必須です。
- 原作先行ネタバレ、露骨・攻撃的表現、削除済み投稿は除外します。
- アニメ映像、公式画像、音楽、Redditスクリーンショットは取得しません。
- `assets/approved/` と `assets/bgm/` 以外の外部素材は動画へ入りません。
- デモは合成コメントとテスト音声で、公開用ではありません。

## セットアップ

```powershell
cd anime_reddit_video
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install -e .
Copy-Item .env.example .env
```

`.env` にReddit applicationの値を設定します。script型ユーザー認証は使わず、
read-only application credentialsを想定しています。認証情報はログへ出しません。

VOICEVOX Engineを `http://127.0.0.1:50021` で起動してください。既定話者はNo.7
（speaker ID 30）です。VOICEVOXが利用できない場合、通常実行は失敗します。
`--demo` のときだけ、メディア工程確認用の合成テスト音を使用できます。

## 実行

```powershell
# 1. Reddit公式APIから取得（検索語とURLはconfig.yamlで指定）
python -m anime_reddit_video.cli fetch --config config.yaml

# 2. フィルタ、分析、台本、音声、字幕、動画、QA
python -m anime_reddit_video.cli build --config config.yaml

# APIキーなしで全工程を確認
python -m anime_reddit_video.cli demo --config config.yaml

# このリポジトリで同梱ランタイムとproject-local .vendorを使う場合
.\run_demo.ps1

# テスト
python -m unittest discover -s tests -v
```

`fetch` は `data/raw/reddit_*.json`、処理結果は `data/processed/`、成果物は
`output/`、実行ログは `logs/` に保存されます。エラー時にもJSONLログを残します。

## 人手確認ポイント

1. `episode_facts.yaml` に第2話までで映像確認できた事実だけを記入し、
   `reviewed: true` にする。
2. `data/processed/excluded_comments.json` の除外理由と、
   `analysis.json` の原作ネタバレ候補を確認する。
3. `output/script/script.md` の `[本編事実]`、`[Reddit意見]`、
   `[投稿者考察]`、`[未確認推測]` の区別と各 `source_ids` を確認する。
4. `output/qa/report.json` が `fail` を含まないことを確認する。
5. 使用許諾済み素材のライセンスを `assets/licenses.yaml` に記録する。

Reddit APIの利用条件・レート制限は変更され得るため、運用前にRedditの最新Developer
TermsとData API Termsも確認してください。
