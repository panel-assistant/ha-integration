/** Hand a refused ADB install to the panel's Files app. Kept identical to files_install.py. */
export const SHELL_REFUSAL = 'SHELL Not Allowed';
export const FILES_APK = '/sdcard/Download/panel-assistant-setup.apk';
const FILES_APP = 'com.android.documentsui';
const INSTALL_OP = `${FILES_APP} REQUEST_INSTALL_PACKAGES`;
const RECORD = '/data/local/tmp/ha-paneld-files-install';

export function openFilesInstall(remoteApk, apkSha256) {
  return `if : >> ${RECORD} && cp ${remoteApk} ${FILES_APK} && ` +
    `[ "$(sha256sum ${FILES_APK})" = '${apkSha256}  ${FILES_APK}' ] && ` +
    `{ appops get ${INSTALL_OP} | grep -q ': allow' || ` +
    `{ echo given >> ${RECORD} && appops set ${INSTALL_OP} allow; }; } && ` +
    'input keyevent KEYCODE_WAKEUP; then ' +
    `hp_files=$(am start -n ${FILES_APP}/.files.FilesActivity 2>&1); ` +
    'hp_opened=$?; echo "$hp_files"; ' +
    'case "$hp_files" in *Error*) false ;; *) [ "$hp_opened" -eq 0 ] ;; esac; ' +
    'else false; fi';
}
export function clearFilesInstall() {
  return `{ if [ -e ${RECORD} ]; then rm -f ${FILES_APK}; ` +
    `if [ -s ${RECORD} ]; then appops set ${INSTALL_OP} default; fi && ` +
    `[ ! -e ${FILES_APK} ] && rm -f ${RECORD}; fi; } ` +
    '>/dev/null 2>&1';
}
