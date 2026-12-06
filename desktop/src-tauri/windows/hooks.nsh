; 安裝檔的共用設定（tauri.conf.json 的 installerHooks）。離線安裝檔的 offline-hooks.nsh 會再引入這個檔。
; Tauri 的範本在任何區段之前引入掛鉤檔，所以這裡可以放編譯器的設定。
;
; LZMA 的字典由 NSIS 預設的 8 MB 加大：安裝檔的內容大多是上百 MB 的執行檔（Hyper、WebView2），字典小的時候
; 找不到距離較遠的重複內容。解壓縮時多用的記憶體等於字典的大小。
SetCompressorDictSize 64

; 安裝後以 NTFS 的壓縮存放安裝的檔案（Windows 10 以後的 compact /EXE:LZX，給不會再改的執行檔用的）：不刪任何檔案，
; 讀取時由檔案系統解開，程式不必知道。引擎在磁碟上由約 756 MiB 降到約 275 MiB，WebView2 固定版本由 945 降到約 408 MiB；
; 檔案總管的「大小」不變，少的是「磁碟大小」。不是 NTFS、Windows 太舊或被原則擋下時 compact 會失敗：不影響安裝，
; 檔案照原樣放著。更新時安裝程式重寫檔案，這裡再壓一次。$SYSDIR 在 32 位元的安裝程式裡是 SysWOW64，那裡也有 compact.exe。
!macro TMIG_COMPACT_INSTALLED
  DetailPrint "壓縮安裝的檔案以節省磁碟空間（約一、兩分鐘）"
  nsExec::Exec '"$SYSDIR\compact.exe" /C /S:"$INSTDIR" /EXE:LZX /I /Q'
  Pop $0
!macroend

!ifndef TMIG_OFFLINE_HOOKS
  !macro NSIS_HOOK_POSTINSTALL
    !insertmacro TMIG_COMPACT_INSTALLED
  !macroend
!endif
