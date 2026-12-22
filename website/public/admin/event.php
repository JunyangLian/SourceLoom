<?php
declare(strict_types=1);
require __DIR__.'/common.php';
if ($_SERVER['REQUEST_METHOD']!=='POST') reply(405);
if (($_SERVER['HTTP_DNT']??'')==='1' || ($_SERVER['HTTP_SEC_GPC']??'')==='1') reply(204);
if (!str_starts_with($_SERVER['CONTENT_TYPE']??'', 'application/json')) reply(415);
if ((int)($_SERVER['CONTENT_LENGTH']??0)>512) reply(413);
$raw=file_get_contents('php://input',false,null,0,513);
$data=json_decode($raw,true);
if (strlen($raw)>512 || !is_array($data) || count($data)!==3) reply(400);
foreach (['event','id','source'] as $key) if(!is_string($data[$key]??null))reply(400);
$event=$data['event'];
if (!preg_match('/^[0-9a-f]{32}$/D',$data['id']) || !isset(SOURCES[$data['source']]) ||
    (!in_array($event,ACTIONS,true) && !isset(FEATURES[$event]))) reply(400);
$db=db();
if (!rate($db,'events',60,240)) reply(429);
$visitor=substr(hash_hmac('sha256',$data['id'],meta($db,'secret')),0,32);
$db->prepare('INSERT INTO hits VALUES(?,?,?,?,?,1) ON CONFLICT(day,visitor,event,source,version) DO UPDATE SET n=n+1')
   ->execute([date('Y-m-d'),$visitor,$event,$data['source'],RELEASE]);
reply(204);
