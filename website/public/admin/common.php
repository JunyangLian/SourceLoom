<?php
declare(strict_types=1);
date_default_timezone_set('Asia/Shanghai');
umask(0077);
const RELEASE = '0.13.0';
const SIZES = ['0.7.0'=>241379824,'0.11.0'=>241765912,'0.12.0'=>185830571,'0.13.0'=>186423571];
const SOURCES = ['xhs'=>'小红书','github'=>'GitHub','wechat'=>'微信','search'=>'搜索引擎','site'=>'站内','direct'=>'直接 / 未知','other'=>'其他网站'];
const FEATURES = ['preview'=>'原文预览','search'=>'资料检索','ai'=>'智能回答','compare'=>'版本对比','markdown'=>'Markdown','translate'=>'对照翻译','pet'=>'桌面小精灵'];
const ACTIONS = ['pv','play','backup','download'];

function dataDir(): string {
    return getenv('SL_DATA_DIR') ?: '/www/sourceloom-stats';
}
function reply(int $code, string $text=''): never {
    http_response_code($code);
    header('Content-Type: text/plain; charset=utf-8');
    exit($text);
}
if (PHP_SAPI !== 'cli') {
    ini_set('display_errors','0');
    header('Cache-Control: no-store');
    header('X-Robots-Tag: noindex, nofollow');
    header('Referrer-Policy: strict-origin');
    header('X-Content-Type-Options: nosniff');
    header("Content-Security-Policy: default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");
    set_exception_handler(static function(Throwable $error) {
        error_log('SourceLoom stats: '.$error->getMessage());
        reply(503,'统计暂不可用，请检查 PHP 8.2、pdo_sqlite、私有目录权限和初始化状态。');
    });
    $local = PHP_SAPI==='cli-server' && in_array($_SERVER['REMOTE_ADDR'],['127.0.0.1','::1'],true);
    $secure = in_array($_SERVER['HTTPS']??'', ['on','1'],true);
    if (!$local && !$secure) reply(403,'请使用 HTTPS 访问。');
    if ($_SERVER['REQUEST_METHOD']==='POST') {
        $origin = ($secure?'https://':'http://').$_SERVER['HTTP_HOST'];
        if (($_SERVER['HTTP_ORIGIN']??'')!==$origin) reply(403);
    }
}
function db(bool $create=false): PDO {
    $file = dataDir().'/metrics.sqlite';
    if (!$create && !is_file($file)) throw new RuntimeException('Missing private database');
    $db = new PDO('sqlite:'.$file,null,null,[PDO::ATTR_ERRMODE=>PDO::ERRMODE_EXCEPTION,PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
    $db->exec('PRAGMA busy_timeout=4000');
    return $db;
}
function rows(PDO $db, string $sql, array $args=[]):array {
    $s=$db->prepare($sql);
    $s->execute($args);
    return $s->fetchAll();
}
function val(PDO $db,string $sql,array $args=[]):mixed {
    $s=$db->prepare($sql);
    $s->execute($args);
    return $s->fetchColumn();
}
function meta(PDO $db,string $name):string {
    return (string)val($db,'SELECT value FROM meta WHERE name=?',[$name]);
}
function setMeta(PDO $db,string $name,string $value):void {
    $db->prepare('INSERT OR REPLACE INTO meta(name,value) VALUES (?,?)')->execute([$name,$value]);
}
function rate(PDO $db,string $purpose,int $period,int $limit):bool {
    $bucket=intdiv(time(),$period);
    $key=hash_hmac('sha256',$bucket.'|'.$purpose.'|'.$_SERVER['REMOTE_ADDR'],meta($db,'secret'));
    $db->prepare('INSERT INTO throttle VALUES(?,1,?) ON CONFLICT(k) DO UPDATE SET n=n+1')->execute([$key,($bucket+1)*$period]);
    if (random_int(1,24)===1) $db->prepare('DELETE FROM throttle WHERE expires<=?')->execute([time()]);
    return val($db,'SELECT n FROM throttle WHERE k=?',[$key])<=$limit;
}
function h(string $value):string {
    return htmlspecialchars($value,ENT_QUOTES|ENT_SUBSTITUTE,'UTF-8');
}
