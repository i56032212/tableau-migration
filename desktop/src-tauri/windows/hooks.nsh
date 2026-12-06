; 安裝檔的共用設定（tauri.conf.json 的 installerHooks）。離線安裝檔的 offline-hooks.nsh 會再引入這個檔。
; Tauri 的範本在任何區段之前引入掛鉤檔，所以這裡可以放編譯器的設定。
;
; LZMA 的字典由 NSIS 預設的 8 MB 加大：安裝檔的內容大多是上百 MB 的執行檔（Hyper、WebView2），字典小的時候
; 找不到距離較遠的重複內容。解壓縮時多用的記憶體等於字典的大小。
SetCompressorDictSize 64
