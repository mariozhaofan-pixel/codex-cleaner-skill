---
name: codex-cleaner-skill
description: "Codex Cleaner。檢查及清理 Codex 會話內嵌圖片、影片預覽、工具試聽音訊、抽幀、瀏覽器快取與舊日誌，診斷 WebSocket 重連、Invalid image 與大型 JSONL / Zstandard 會話。也可依指定工具盤點 Claude Code、Pi、OpenCode、Gemini CLI 快取，或離線整理指定 Codex SQLite。適用於 Codex 清理、codex-clean、Cleaner、清快取、清缓存和會話瘦身。"
metadata:
  short-description: "Codex 會話與快取清理，支援安全回收和壓縮會話"
---

# Codex Cleaner（Windows 整合版）

以此目錄為工作目錄，使用本機 Python 3.12 x64，命令加 `-B -X utf8`。處理 .zst 會話需要安裝 requirements.txt 所列的 zstandard。請使用已安裝依賴的同一 Python 環境。比較、診斷、預估空間、安裝工具時只掃描。使用者要求清理後，先掃再按指定範圍處理，沿用已給的授權，不替使用者清空回收站。

## 優先保留原素材和成品

只清工具回傳的圖片或影片預覽時，單一及批次命令都加 `--tool-only`。需要同時清工具試聽時再加 `--include-tool-audio`。掃描與執行須使用相同的媒體選項。未加 `--tool-only` 的圖片模式也會處理使用者上傳的內嵌圖片、生成結果與文字中的內嵌影像。只有使用者明確要求移除這些內容時才用該模式。若必須保留的原素材或結果可能只存在於工具回傳裡，請先確認另有獨立檔案，否則跳過。

## 分辨需求

- **一般快取與日誌**。先執行 `python -B -X utf8 scripts/codex_clean.py --scan --age 7 --json`。按回傳的 `name` 及 `action` 選擇可回收項，例如 `--clean --only desktop-logs --age 7`。只在使用者明確指定其他工具時加 `--target claude-code|pi|opencode|gemini`。`--target all` 僅限盤點。`--dry-run` 不寫入，`--exclude` 可縮小範圍。`report_only` 為占用參考，包含外掛和執行依賴。`blocked_by_running_app` 代表需等程式關閉。不可用整個目錄大小、WAL 大小或資料庫大小宣稱可釋放空間。
- **單一會話**。執行 `python -B -X utf8 scripts/imageclean.py --thread UUID`，或用 `--path "完整路徑"`。支援普通與壓縮 rollout。明確要求清內嵌圖片時加 `--apply --recycle`，會把原檔按原路徑送回收站，精簡版留在原處。使用者要求獨立備份才改用 `--apply` 不加 `--recycle`，可指定 `--backup-root`。對話中的內嵌媒體會改為文字提示，不能承諾原圖片仍可在歷史中查看。
- **全域會話**。只有明確要求全域會話、全部圖片或批次會話清理時使用。先 `python -B -X utf8 scripts/rollout_batch.py --tool-only` 盤點，必要時加 `--min-mb 10 --limit 20` 做有標示的部分掃描。執行時保持相同範圍並加 `--apply --recycle`。會掃描 sessions 與 archived_sessions，跳過使用中、損壞或已變動的檔案。報告未處理數目與原因。回收站須容納整個舊檔，空間不足時停止，不擅改系統上限。
- **工具音訊**。兩個會話命令預設只統計工具試聽音訊。只清試聽時用 `--audio-only`。使用者明確要求連同圖片清除工具回傳的音訊時用 `--include-tool-audio`。不會清除使用者錄音或獨立音訊檔案。
- **專案抽幀**。一般清快取不掃專案。使用者明確要求清理審片資料時，在指定範圍找 `analysis_manifest.json`，檢查產生工具、進度、原片、成品及外部引用。執行 `python -B -X utf8 scripts/evidence_cache.py --manifest "清單絕對路徑" --group frames`，可選 contacts、audio。明確指定同時清除抽幀與審片音軌時使用 frames+audio，兩組均在回收前核實。僅對核實已完成、未被其他工作使用且成品不依賴的項目加 `--apply --result "已核實的獨立交付檔絕對路徑"`。清單可能永久標為 prepared_review_pending。此時依同目錄 review_state.json 和本機 review_progress.py 校驗結果判斷，以 review_complete 為準。無逐幀雜湊的新格式另驗原片雜湊、索引、時間戳、PNG 尺寸和檔案大小。缺少證據、驗證器已更新或審閱未完成時保留。回收後再驗原審閱進度前，須先還原相關素材。
- **資料庫**。只在使用者指定資料庫維護時使用，例如 `python -B -X utf8 scripts/codex_clean.py --clean --only logs-db --vacuum`。這是原地整理，不進回收站。僅限關閉 Codex 後由獨立終端執行，禁用時如實報告。不可刪主檔、WAL、SHM、重建日誌庫或改寫聊天記錄表。

## 保護及核驗

下載目錄（含 Download、Downloads、下载、下載）、原素材、成片、已交付圖片、模型、憑證和技能目錄不得當作快取回收。不要跟隨連結或重解析點。不要強制結束使用中的程式。沒有符合條件的項目就報零，不要擴大範圍。禁止使用永久刪除作為回收失敗的替代。

執行後看 JSON 及結束碼。分別報告已核驗的回收量、會話精簡前後大小、略過及失敗項。工具在改寫前後均驗證 JSONL 行數和內容。若使用備份模式，提供備份及還原腳本路徑。若原會話已在介面載入，可重新開啟確認。回收站仍占磁碟空間，不把回收量當成已釋放空間。
