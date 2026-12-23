.mode column
.headers on
.width 8 5 7 7 4 7 32 60
SELECT substr(l.id,1,8) story, count(*) rows, sum(coalesce(s.standing,'')='demoted') demoted, sum(coalesce(s.standing,'')!='demoted') trusted, l.rung, json_extract(l.analysis,'$.composite.version') version, l.surfaced_at, substr(l.title,1,60) lead
FROM content l JOIN content c ON c.story_id=l.id LEFT JOIN sources s ON s.id=c.source_id
WHERE l.id IN (SELECT c2.story_id FROM content c2 JOIN sources s2 ON s2.id=c2.source_id WHERE s2.standing='demoted' AND c2.id!=c2.story_id)
GROUP BY l.id HAVING max(datetime(c.fetched_at)) > datetime('now','-7 days') ORDER BY rows DESC;
