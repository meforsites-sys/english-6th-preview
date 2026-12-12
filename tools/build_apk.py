# -*- coding: utf-8 -*-
"""Build a signed APK for English 6th Preview (إنجليزي السادس الإعدادي) without Gradle.

Uses Android SDK build-tools directly (same pattern as gpt-paid):
aapt2 -> javac -> d8 -> zipalign -> apksigner.

Usage:
    E6PREVIEW_KS_PASS=... python3 tools/build_apk.py

Signing key:
  - If release-preview.jks exists in the repo root it is used (never committed).
  - Otherwise a fresh ephemeral keystore is generated in the temp dir
    (useful for CI); its password comes from E6PREVIEW_KS_PASS (default: ci-only password).
"""
import io, os, re, sys, glob, shutil, subprocess, zipfile, tempfile

EXE = '.exe' if os.name == 'nt' else ''
sys.stdout.reconfigure(encoding='utf-8')

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
AND = os.path.join(ROOT, 'android')
WEB_INDEX = os.path.join(ROOT, 'english_6th_preview.html')
FONTS_DIR = os.path.join(ROOT, 'assets', 'fonts')
DIST = os.path.join(ROOT, 'dist')
TMP = os.path.join(tempfile.gettempdir(), 'e6previewbuild')
KEYSTORE = os.path.join(ROOT, 'release-preview.jks')

PKG_JAVA = os.path.join(AND, 'java', 'com', 'alshallah', 'english6preview', 'MainActivity.java')
MIN_SDK = 24
TARGET_SDK = 34
VERSION_CODE = 3
VERSION_NAME = '1.2.0'
OUT_NAME = 'English6th_Preview_v1.2.0.apk'
KS_PASS = os.environ.get('E6PREVIEW_KS_PASS', '') or 'preview-ci-only'
KS_ALIAS = os.environ.get('E6PREVIEW_KS_ALIAS', 'preview6')

SDK_CANDIDATES = [
    os.environ.get('ANDROID_HOME'),
    os.environ.get('ANDROID_SDK_ROOT'),
    os.path.join(os.path.expanduser('~'), 'android-sdk'),
    os.path.join(os.path.expanduser('~'), 'Android', 'Sdk'),
    '/usr/local/lib/android/sdk',
    '/opt/android-sdk',
    r'C:\Android\Sdk',
]
JAVA_CANDIDATES = [
    os.environ.get('JAVA_HOME'),
    '/usr/lib/jvm/java-17-openjdk-amd64',
    '/usr/lib/jvm/java-21-openjdk-amd64',
    r'C:\Program Files\Android\Android Studio\jbr',
]

def die(msg):
    print('ERROR:', msg)
    sys.exit(1)

def find_sdk():
    for c in SDK_CANDIDATES:
        if c and os.path.isdir(c) and os.path.isdir(os.path.join(c, 'build-tools')):
            return c
    die('Android SDK not found (set ANDROID_HOME)')

def find_java():
    for c in JAVA_CANDIDATES:
        if c and os.path.isfile(os.path.join(c, 'bin', 'javac' + EXE)):
            return c
    javac = shutil.which('javac')
    if javac:
        return os.path.dirname(os.path.dirname(os.path.realpath(javac)))
    hits = glob.glob(os.path.join(ROOT, '.tools', 'jdk*', 'bin', 'javac' + EXE))
    if hits:
        return os.path.dirname(os.path.dirname(hits[0]))
    die('JDK (javac) not found — install JDK 17 or set JAVA_HOME')

def newest_dir(parent, prefix):
    cands = [d for d in os.listdir(parent) if d.startswith(prefix) and os.path.isdir(os.path.join(parent, d))]
    if not cands:
        die('missing ' + prefix + ' in ' + parent)
    def key(d):
        m = re.split(r'[.\-]', d)
        out = []
        for x in m:
            out.append((0, int(x)) if x.isdigit() else (1, x))
        return out
    cands.sort(key=key)
    return os.path.join(parent, cands[-1])

def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.decode('utf-8', 'replace')
    if p.returncode != 0:
        print(out)
        die('failed: ' + ' '.join(str(c) for c in cmd))
    return out

def ensure_ephemeral_keystore(keytool, dest):
    print('keystore: generating ephemeral signing key')
    run([keytool, '-genkeypair', '-v', '-keystore', dest,
         '-alias', KS_ALIAS, '-keyalg', 'RSA', '-keysize', '2048',
         '-validity', '10000', '-storepass', KS_PASS, '-keypass', KS_PASS,
         '-dname', 'CN=English 6th Preview, O=meforsites-sys, C=IQ'])

def main():
    if not os.path.isfile(WEB_INDEX):
        die('missing ' + WEB_INDEX)
    sdk = find_sdk()
    java = find_java()
    bt = newest_dir(os.path.join(sdk, 'build-tools'), '')
    plat = newest_dir(os.path.join(sdk, 'platforms'), 'android-')
    android_jar = os.path.join(plat, 'android.jar')
    aapt2 = os.path.join(bt, 'aapt2' + EXE)
    zipalign = os.path.join(bt, 'zipalign' + EXE)
    d8_jar = os.path.join(bt, 'lib', 'd8.jar')
    apksigner_jar = os.path.join(bt, 'lib', 'apksigner.jar')
    java_exe = os.path.join(java, 'bin', 'java' + EXE)
    javac = os.path.join(java, 'bin', 'javac' + EXE)
    keytool = os.path.join(java, 'bin', 'keytool' + EXE)

    print('SDK     :', sdk)
    print('Build   :', bt)
    print('Platform:', plat)
    print('JDK     :', java)

    for d in (TMP, DIST):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(TMP, exist_ok=True)
    os.makedirs(DIST, exist_ok=True)

    # 1) assets: single-file app + fonts (works fully offline)
    assets = os.path.join(TMP, 'assets')
    os.makedirs(os.path.join(assets, 'fonts'), exist_ok=True)
    shutil.copyfile(WEB_INDEX, os.path.join(assets, 'index.html'))
    for f in glob.glob(os.path.join(FONTS_DIR, '*')):
        shutil.copyfile(f, os.path.join(assets, 'fonts', os.path.basename(f)))
    print('asset   : index.html %.0f KB + fonts' % (os.path.getsize(WEB_INDEX) / 1024))

    # 2) compile resources from a copied ASCII-safe project tree
    proj = os.path.join(TMP, 'project')
    shutil.copytree(AND, proj)
    res_dir = os.path.join(proj, 'res')
    manifest = os.path.join(proj, 'AndroidManifest.xml')
    java_dir = os.path.join(proj, 'java')

    res_zip = os.path.join(TMP, 'res.zip')
    run([aapt2, 'compile', '--dir', res_dir, '-o', res_zip])
    print('[1/6] resources compiled')

    # 3) link manifest + resources + assets
    base_apk = os.path.join(TMP, 'base.ap_')
    gen_dir = os.path.join(TMP, 'gen')
    os.makedirs(gen_dir, exist_ok=True)
    run([aapt2, 'link', '-o', base_apk, '-I', android_jar, '--manifest', manifest,
         '-R', res_zip, '-A', assets, '--java', gen_dir,
         '--min-sdk-version', str(MIN_SDK), '--target-sdk-version', str(TARGET_SDK),
         '--version-code', str(VERSION_CODE), '--version-name', VERSION_NAME,
         '--auto-add-overlay'])
    print('[2/6] linked')

    # 4) compile java
    classes = os.path.join(TMP, 'classes')
    os.makedirs(classes, exist_ok=True)
    srcs = [PKG_JAVA.replace(AND, proj)]
    srcs += glob.glob(os.path.join(gen_dir, '**', 'R.java'), recursive=True)
    run([javac, '-encoding', 'UTF-8', '--release', '11', '-nowarn',
         '-classpath', android_jar, '-d', classes] + srcs)
    print('[3/6] javac ok (%d files)' % len(srcs))

    # 5) dex
    dex_dir = os.path.join(TMP, 'dex')
    os.makedirs(dex_dir, exist_ok=True)
    class_files = glob.glob(os.path.join(classes, '**', '*.class'), recursive=True)
    argfile = os.path.join(TMP, 'classes.txt')
    io.open(argfile, 'w', encoding='utf-8').write('\n'.join(class_files))
    run([java_exe, '-cp', d8_jar, 'com.android.tools.r8.D8', '--release',
         '--min-api', str(MIN_SDK), '--lib', android_jar, '--output', dex_dir, '@' + argfile])
    print('[4/6] dex ok (%d classes)' % len(class_files))

    # 6) package + align
    unsigned = os.path.join(TMP, 'app-unsigned.apk')
    shutil.copyfile(base_apk, unsigned)
    with zipfile.ZipFile(unsigned, 'a', zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(dex_dir, 'classes.dex'), 'classes.dex')
    aligned = os.path.join(TMP, 'app-aligned.apk')
    run([zipalign, '-p', '-f', '4', unsigned, aligned])
    print('[5/6] packaged + aligned')

    # 7) sign (existing local keystore if present, else ephemeral CI key)
    if os.path.isfile(KEYSTORE):
        ks_used = KEYSTORE
        print('keystore: using local release-preview.jks')
    else:
        ks_used = os.path.join(TMP, 'ephemeral.jks')
        ensure_ephemeral_keystore(keytool, ks_used)
    signed = os.path.join(TMP, 'app-signed.apk')
    run([java_exe, '-jar', apksigner_jar, 'sign',
         '--ks', ks_used, '--ks-pass', 'pass:' + KS_PASS, '--key-pass', 'pass:' + KS_PASS,
         '--ks-key-alias', KS_ALIAS,
         '--v1-signing-enabled', 'true', '--v2-signing-enabled', 'true',
         '--v3-signing-enabled', 'true', '--min-sdk-version', str(MIN_SDK),
         '--out', signed, aligned])
    verify = run([java_exe, '-jar', apksigner_jar, 'verify', '--print-certs', signed])
    print('[6/6] signed + verified')
    for line in verify.splitlines():
        if 'SHA-256' in line or 'Signer' in line:
            print('      ', line.strip())

    final_apk = os.path.join(DIST, OUT_NAME)
    shutil.copyfile(signed, final_apk)

    badging = run([aapt2, 'dump', 'badging', final_apk])
    for line in badging.splitlines():
        if line.startswith('package:') or line.startswith('application-label') or line.startswith('sdkVersion'):
            print('      ', line.strip())

    print('\nAPK :', final_apk)
    print('SIZE: %.0f KB (%.2f MB)' % (os.path.getsize(final_apk) / 1024.0, os.path.getsize(final_apk) / 1048576.0))

if __name__ == '__main__':
    main()
