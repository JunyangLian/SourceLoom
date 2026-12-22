<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') {http_response_code(404);exit;}
require __DIR__.'/common.php';
if (function_exists('posix_geteuid') && posix_geteuid()===0) {
    exit("请以 PHP 站点用户 www 运行，避免生成仅 root 能访问的数据库。\n");
}
if (!in_array('sqlite',PDO::getAvailableDrivers(),true)) exit("请启用 PHP 的 pdo_sqlite 扩展。\n");
$action=$argv[1]??'help';
if ($action==='init' || $action==='reset') {
    if (!is_dir(dataDir()) && !mkdir(dataDir(),0700,true)) throw new RuntimeException('Private directory not writable');
    $db=db($action==='init');
    $db->exec('PRAGMA journal_mode=WAL');
    $db->exec('CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY,value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS throttle(k TEXT PRIMARY KEY,n INTEGER,expires INTEGER);
      CREATE TABLE IF NOT EXISTS hits(day TEXT,visitor TEXT,event TEXT,source TEXT,version TEXT,n INTEGER,
        PRIMARY KEY(day,visitor,event,source,version)) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS hit_type ON hits(event,day);
      CREATE TABLE IF NOT EXISTS transfers(day TEXT,version TEXT,fulls INTEGER,ranges INTEGER,incomplete INTEGER,bytes INTEGER,
        PRIMARY KEY(day,version)) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS page_logs(day TEXT PRIMARY KEY,n INTEGER);
      CREATE TABLE IF NOT EXISTS offsets(fileid TEXT PRIMARY KEY,pos INTEGER,anchor TEXT);');
    if (meta($db,'password')!=='' && $action==='init') exit("已初始化，原密码和数据不变。\n");
    if (!meta($db,'secret')) setMeta($db,'secret',bin2hex(random_bytes(32)));
    $password=bin2hex(random_bytes(16));
    setMeta($db,'password',password_hash($password,PASSWORD_DEFAULT));
    echo "统计后台密码（仅显示这一次，请保存）\n",$password,"\n";
    exit;
}
if ($action!=='import' || empty($argv[2])) exit("用法：php cli.php init | reset | import /path/to/access.log\n");

$db=db();
$file=$argv[2]==='-' ? STDIN : fopen($argv[2],'rb');
if (!$file) throw new RuntimeException('Cannot read log');
if (fseek($file,0)!==0) throw new RuntimeException('请用 < 重定向日志文件，不支持管道。');
$lock=fopen(dataDir().'/import.lock','c');
if (!flock($lock,LOCK_EX|LOCK_NB)) exit("同步正在进行。\n");
$info=fstat($file);
$fileid=$info['ino'] ? $info['dev'].'-'.$info['ino'] : hash('sha256',(string)realpath($argv[2]));
function anchor($file,int $offset):string {
    $length=min(1024,$offset);
    if(!$length) return '';
    fseek($file,$offset-$length);
    return hash('sha256',fread($file,$length));
}
$saved=rows($db,'SELECT pos,anchor FROM offsets WHERE fileid=?',[$fileid])[0]??null;
$pos=(int)($saved['pos']??0);
if($pos && ($pos>$info['size'] || anchor($file,$pos)!==$saved['anchor'])) $pos=0;
fseek($file,$pos);
$days=$pages=[];
$seen=$valid=$matches=0;
while (($line=fgets($file))!==false) {
    if (!str_ends_with($line,"\n")) break;
    $pos=ftell($file);
    $seen++;
    if (!preg_match('~\[([^]]+)\]\s+"([A-Z]+) ([^ ]+) HTTP/[\d.]+"\s+(\d{3})\s+(\d+|-)(?:\s|$)~',$line,$m))continue;
    $valid++;
    if($m[2]!=='GET'||!in_array($m[4],['200','206'],true)) continue;
    $path=explode('?',$m[3],2)[0];
    if(!str_starts_with($path,'/SourceLoom/'))continue;
    $dt=DateTimeImmutable::createFromFormat('d/M/Y:H:i:s O',$m[1]);
    if(!$dt)continue;
    $day=$dt->setTimezone(new DateTimeZone('Asia/Shanghai'))->format('Y-m-d');
    if(in_array($path,['/SourceLoom/','/SourceLoom/index.html'],true) && $m[4]==='200') {
        $pages[$day]=($pages[$day]??0)+1;
    }
    if(!preg_match('~^/SourceLoom/assets/SourceLoom_([0-9]+\.[0-9]+\.[0-9]+)_x64-setup\.exe$~D',$path,$v)) continue;
    $version=$v[1];
    $matches++;
    $bytes=(int)$m[5];
    $days[$day][$version]??=[0,0,0,0];
    $index=$m[4]==='206'?1:($bytes===(SIZES[$version]??-1)?0:2);
    $days[$day][$version][$index]++;
    $days[$day][$version][3]+=$bytes;
}
if($seen && !$valid)throw new RuntimeException('无法识别日志格式，未更新进度。请使用 Nginx combined 格式。');
$tail=anchor($file,$pos);
fclose($file);
$db->beginTransaction();
$update=$db->prepare('INSERT INTO transfers VALUES(?,?,?,?,?,?) ON CONFLICT(day,version) DO UPDATE SET
  fulls=fulls+excluded.fulls,ranges=ranges+excluded.ranges,incomplete=incomplete+excluded.incomplete,bytes=bytes+excluded.bytes');
foreach($days as $day=>$versions)foreach($versions as $version=>$counts)$update->execute([$day,$version,...$counts]);
foreach($pages as $day=>$count)$db->prepare('INSERT INTO page_logs VALUES(?,?) ON CONFLICT(day) DO UPDATE SET n=n+excluded.n')->execute([$day,$count]);
$db->prepare('INSERT OR REPLACE INTO offsets VALUES(?,?,?)')->execute([$fileid,$pos,$tail]);
setMeta($db,'imported',date('Y-m-d H:i:s'));
$db->commit();
echo "新增日志 $seen 行，格式匹配 $valid 行，安装包请求 $matches 条。\n";
