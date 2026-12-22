<?php
declare(strict_types=1);
require __DIR__.'/common.php';
$db=db();
$hash=meta($db,'password');
if (!$hash) reply(503,'请先在服务器上完成初始化。');
ini_set('session.use_strict_mode','1');
ini_set('session.use_only_cookies','1');
session_name('SLAdmin');
session_set_cookie_params(['path'=>'/SourceLoom/admin/','secure'=>$secure,'httponly'=>true,'samesite'=>'Strict']);
session_start();
$_SESSION['token']??=bin2hex(random_bytes(24));
$error='';
if ($_SERVER['REQUEST_METHOD']==='POST') {
    if (!is_string($_POST['token']??null)||!hash_equals($_SESSION['token'],$_POST['token'])) reply(403,'页面已过期，请刷新。');
    if (isset($_POST['logout'])) {
        $_SESSION=[];
        session_destroy();
        setcookie('SLAdmin','',time()-3600,'/SourceLoom/admin/','',$secure,true);
        header('Location: ./index.php',true,303);exit;
    }
    if (!rate($db,'auth',900,10)) {
        http_response_code(429);
        $error='尝试次数较多，请在 15 分钟后再试。';
    } elseif (is_string($_POST['password']??null) && strlen($_POST['password'])<=72 && password_verify($_POST['password'],$hash)) {
        session_regenerate_id(true);
        $_SESSION=['login'=>hash('sha256',$hash),'seen'=>time(),'token'=>bin2hex(random_bytes(24))];
        header('Location: ./index.php',true,303);exit;
    } else {
        http_response_code(401);$error='密码不正确，请重新输入。';
    }
}
$token=h($_SESSION['token']);
$auth=hash_equals(hash('sha256',$hash),$_SESSION['login']??'') && time()-($_SESSION['seen']??0)<3600;
if($auth)$_SESSION['seen']=time();
session_write_close();
function startPage():void { ?>
<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>拾源 · 站点统计</title><link rel="icon" href="../assets/mark.svg"><link rel="stylesheet" href="panel.css">
</head><body>
<?php }
if(!$auth){
    startPage(); ?>
    <main class="entry">
      <form class="login" method="post">
        <img src="../assets/mark.svg" width="48" height="48" alt="">
        <h1>拾源 · 站点统计</h1><p>管理员登录</p>
        <input type="hidden" name="token" value="<?=$token?>">
        <label for="pass">管理密码</label>
        <input id="pass" name="password" type="password" autocomplete="current-password" maxlength="72" required>
        <?php if($error):?><p role="alert"><?=h($error)?></p><?php endif?>
        <button class="primary">登录后台</button>
        <a href="../">← 返回拾源官网</a>
      </form>
    </main></body></html>
    <?php exit;
}
$range=($_GET['days']??'7')==='30'?30:7;
$today=date('Y-m-d');
$from=date('Y-m-d',strtotime('-'.($range-1).' days'));
$dates=[];
for($n=$range-1;$n>=0;$n--){
    $dates[date('Y-m-d',strtotime("-$n days"))]=['pv'=>0,'uv'=>0,'clicks'=>0,'people'=>0,'play'=>0,'fulls'=>0,'ranges'=>0,'incomplete'=>0,'bytes'=>0,'requests'=>0];
}
$visits="COALESCE(SUM(CASE WHEN event='pv' THEN n ELSE 0 END),0) pv,
    COUNT(DISTINCT CASE WHEN event='pv' THEN visitor END) uv,
    COALESCE(SUM(CASE WHEN event='download' THEN n ELSE 0 END),0) clicks,
    COUNT(DISTINCT CASE WHEN event='download' THEN visitor END) people,
    COALESCE(SUM(CASE WHEN event='play' THEN n ELSE 0 END),0) play";
$traffic='COALESCE(SUM(fulls),0) fulls,COALESCE(SUM(ranges),0) ranges,
    COALESCE(SUM(incomplete),0) incomplete,COALESCE(SUM(bytes),0) bytes';
$when=' WHERE day BETWEEN ? AND ?';
$period=[$from,$today];
foreach(["SELECT day,$visits FROM hits","SELECT day,$traffic FROM transfers","SELECT day,SUM(n) requests FROM page_logs"] as $query){
    foreach(rows($db,$query.$when.' GROUP BY day',$period) as $row) {
        $day=$row['day'];unset($row['day']);$dates[$day]=array_replace($dates[$day],$row);
    }
}
$totals=rows($db,"SELECT $visits FROM hits".$when,$period)[0]+rows($db,"SELECT $traffic FROM transfers".$when,$period)[0];
$all=rows($db,"SELECT $visits FROM hits")[0]+rows($db,"SELECT $traffic FROM transfers")[0];
$converted=(int)val($db,"SELECT COUNT(*) FROM (SELECT visitor FROM hits $when GROUP BY visitor HAVING MAX(event='pv')=1 AND MAX(event='download')=1)",$period);
$conversion=$totals['uv']?number_format($converted*100/$totals['uv'],1).'%':'—';
$sync=meta($db,'imported');
if(isset($_GET['csv'])){
    header('Content-Type: text/csv; charset=UTF-8');
    header("Content-Disposition: attachment; filename=\"SourceLoom-$from-$today.csv\"");
    $fp=fopen('php://output','w');
    fwrite($fp,"\xef\xbb\xbf");
    fputcsv($fp,['日期','浏览量','访客','下载点击','点击人数','播放','完整传输','分段请求','其他200','传输字节','首页200请求']);
    foreach(array_reverse($dates,true) as $day=>$stats){
        if(!$sync)foreach(['fulls','ranges','incomplete','bytes','requests'] as $field)$stats[$field]='';
        fputcsv($fp,[$day,...array_values($stats)]);
    }
    exit;
}
$bySource=rows($db,"SELECT source,SUM(n) n FROM hits $when AND event='pv' GROUP BY source ORDER BY n DESC",$period);
$byAction=rows($db,"SELECT event,SUM(n) n FROM hits $when GROUP BY event ORDER BY n DESC",$period);
$versions=rows($db,"SELECT version,$traffic FROM transfers $when GROUP BY version",$period);
$byVersion=array_column($versions,null,'version');
foreach(rows($db,"SELECT version,SUM(n) clicks FROM hits $when AND event='download' GROUP BY version",$period) as $row)$byVersion[$row['version']]['clicks']=$row['clicks'];
$byVersion[RELEASE]??=[];
function bars(array $data,string $key,array $names):void{
    $max=max([1,...array_column($data,'n')]);
    $found=false;
    foreach($data as $item){
        if(!isset($names[$item[$key]]))continue;
        $found=true;
        echo '<div class="bar"><span>'.h($names[$item[$key]]).'</span><meter min="0" max="'.$max.'" value="'.$item['n'].'"></meter><b>'.number_format($item['n']).'</b></div>';
    }
    if(!$found)echo '<p class="empty">这段时间还没有记录</p>';
}
function fmt($n):string{return is_numeric($n)?number_format($n):'—';}
startPage();
?>
<header><div class="wrap nav"><a href="../"><img src="../assets/mark.svg" width="32" height="32" alt="">拾源 SourceLoom</a><span>站点统计</span>
<form method="post"><input type="hidden" name="token" value="<?=$token?>"><button name="logout">退出登录</button></form></div></header>
<main class="wrap">
<div class="headline"><div><h1>官网概览</h1><p>北京时间 · 截至 <?=date('Y-m-d H:i')?>　<a href="?days=<?=$range?>">刷新</a></p></div>
<div class="tools"><div class="toggle"><?php foreach([7,30] as $r):?><a href="?days=<?=$r?>" class="<?=$range===$r?'active':''?>">近 <?=$r?> 天</a><?php endforeach?></div><a class="primary" href="?days=<?=$range?>&amp;csv=1">导出 CSV</a></div></div>
<section class="summary">
<?php foreach([
['浏览量 PV',fmt($totals['pv']),'今日 '.fmt($dates[$today]['pv']).' · 累计 '.fmt($all['pv'])],
['独立访客 UV',fmt($totals['uv']),'今日 '.fmt($dates[$today]['uv']).' · 累计 '.fmt($all['uv'])],
['下载点击',fmt($totals['clicks']),'点击人数 '.fmt($totals['people']).' · 累计点击 '.fmt($all['clicks'])],
['点击转化率',$conversion,fmt($converted).' 位访客点击下载'],
['完整传输',$sync?fmt($totals['fulls']):'—',$sync?'今日 '.fmt($dates[$today]['fulls']).' · 累计 '.fmt($all['fulls']):'等待日志同步']
] as [$label,$value,$hint]):?>
<article><span><?=$label?></span><strong><?=$value?></strong><small><?=$hint?></small></article>
<?php endforeach?>
</section>
<article class="trend"><div class="row"><h2>访问与下载趋势</h2><p><?=$from?> — <?=$today?></p></div>
<div class="legend"><span>浏览量</span><span>访客数</span><span>下载点击</span><?php if($sync):?><span>完整传输</span><?php endif?></div>
<?php
$metrics=$sync?['pv','uv','clicks','fulls']:['pv','uv','clicks'];
$max=4;foreach($metrics as $m)$max=max($max,...array_column($dates,$m));
$scale=ceil($max/4)*4;
?>
<div class="graph"><svg viewBox="0 0 1000 246" role="img" aria-label="每日浏览量、访客与下载趋势，详细数据见下表">
<?php for($j=0;$j<=4;$j++):$y=14+49*$j;?>
<line x1="53" x2="970" y1="<?=$y?>" y2="<?=$y?>"/><text x="41" y="<?=$y+5?>" text-anchor="end"><?=$scale*(4-$j)/4?></text>
<?php endfor?>
<?php foreach($metrics as $index=>$m):
  $xy=[];foreach(array_values($dates) as $j=>$stats)$xy[]=[round(55+911*$j/($range-1),1),round(210-196*$stats[$m]/$scale,1)]; ?>
<g class="line<?=$index?>"><polyline points="<?=implode(' ',array_map(fn($pair)=>implode(',',$pair),$xy))?>"/>
<?php foreach($xy as $j=>[$x,$y]):$day=array_keys($dates)[$j];?>
<circle cx="<?=$x?>" cy="<?=$y?>" r="<?=$range===7?4:2.6?>"><title><?=$day?> · <?=$dates[$day][$m]?></title></circle>
<?php if($index===0 && ($range===7||$j%5===0||$j===29)):?><text x="<?=$x?>" y="239" text-anchor="middle"><?=substr($day,5)?></text><?php endif?>
<?php endforeach?></g>
<?php endforeach?></svg></div></article>
<section class="pair">
<article><h2>访问来源 <small>按浏览量</small></h2><?php bars($bySource,'source',SOURCES)?></article>
<article><h2>官网互动 <small>按操作次数</small></h2><?php bars($byAction,'event',['play'=>'宣传片播放','backup'=>'备用下载']+FEATURES)?></article>
</section>
<article><div class="row"><h2>版本下载</h2><p><?=$sync?'最近同步 '.h($sync):'尚未同步 Nginx 日志'?></p></div>
<div class="scroll"><table><thead><tr><th>版本</th><th>下载点击</th><th>完整传输</th><th>分段请求</th><th>其他 200</th><th>传输量</th></tr></thead>
<tbody><?php foreach($byVersion as $v=>$s):?><tr><td>v<?=h((string)$v)?></td><td><?=fmt($s['clicks']??0)?></td>
<?php foreach(['fulls','ranges','incomplete'] as $k):?><td><?=$sync?fmt($s[$k]??0):'—'?></td><?php endforeach?>
<td><?=$sync?number_format(($s['bytes']??0)/1048576,1).' MiB':'—'?></td></tr><?php endforeach?></tbody></table></div>
<p class="note">完整传输只计返回 200 且发送字节数与安装包大小一致的请求。分段、续传和其他响应单列，不代表实际安装人数。<?=!$sync?'开启计划任务后，这里将显示日志统计。':''?></p></article>
<article><h2>每日明细</h2><div class="scroll"><table><thead><tr><th>日期</th><th>浏览量</th><th>访客</th><th>点击</th><th>播放</th><th>完整传输</th><th>首页请求</th></tr></thead>
<tbody><?php foreach(array_reverse($dates,true) as $day=>$s):?><tr><td><?=$day?></td><?php foreach(['pv','uv','clicks','play','fulls','requests'] as $k):?><td><?=!$sync&&in_array($k,['fulls','requests'])?'—':fmt($s[$k])?></td><?php endforeach?></tr><?php endforeach?></tbody></table></div>
<p class="note">访客按 30 天有效的随机浏览器标识估算。转化率为所选日期内有下载点击的访客占比。关闭统计或拦截脚本的浏览器不会计入。首页请求来自服务器访问日志，可能包含爬虫，未计入浏览量。</p></article>
</main></body></html>
