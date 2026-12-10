# ロゴの受け取り箱

ここに **zip**(中は PNG / JPG / WebP のロゴ画像)を保存(GitHub で「Add file → Upload files」)すると、
自動でロゴが登録されます。

- 画像のファイル名が **チーム名** に合っているものを、そのチームのロゴとして `logos/` に保存します(例: `Team Secret x BOOM.png`、`la masia.jpg`)。
- すでにロゴがあるチームは上書きします。
- 名前が合わなかった画像は `logo_inbox/unmatched/` に残ります。ファイル名をチーム名に直して zip にし直すか、そのまま置けば次回また照合します。
- 処理が終わった zip は削除されます。結果は `logo_inbox/last_import.txt` に出ます。
