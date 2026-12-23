.mode column
.headers on
WITH st AS (SELECT c.story_id, count(*) n, sum(coalesce(s.standing,'')!='demoted') nt, max(datetime(c.fetched_at)) newest FROM content c LEFT JOIN sources s ON s.id=c.source_id WHERE c.story_id IS NOT NULL GROUP BY 1)
SELECT CASE WHEN nt=0 THEN '0' WHEN nt=1 THEN '1' WHEN nt<=3 THEN '2-3' WHEN nt<=8 THEN '4-8' ELSE '9+' END trusted_members, count(*) open_stories, max(nt) largest FROM st WHERE newest > datetime('now','-7 days') GROUP BY 1;
