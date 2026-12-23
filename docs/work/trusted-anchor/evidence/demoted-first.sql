.mode column
.headers on
CREATE TEMP VIEW m AS SELECT c.id, c.story_id, c.fetched_at, c.rung, c.title, coalesce(s.standing,'')='demoted' d FROM content c LEFT JOIN sources s ON s.id=c.source_id WHERE c.story_id IS NOT NULL;
CREATE TEMP VIEW st AS SELECT story_id, count(*) n, sum(d) nd, sum(1-d) nt, max(datetime(fetched_at)) newest, (SELECT d FROM m f WHERE f.story_id=m.story_id ORDER BY datetime(fetched_at), id LIMIT 1) first_d FROM m GROUP BY story_id;
-- open stories
SELECT CASE WHEN nt=0 THEN 'demoted-only' WHEN first_d THEN 'demoted-first, has trusted' ELSE 'trusted-first' END kind, count(*) stories, sum(n>1) multi, sum(n) rows, sum(nd) demoted_rows, sum(CASE WHEN nt>0 THEN nd ELSE 0 END) demoted_in_trusted, sum(nt>0 AND nd>0) with_demoted FROM st WHERE newest > datetime('now','-7 days') GROUP BY 1;
-- all stories since story pipeline
SELECT CASE WHEN nt=0 THEN 'demoted-only' WHEN first_d THEN 'demoted-first, has trusted' ELSE 'trusted-first' END kind, count(*) stories, sum(n>1) multi, sum(n) rows FROM st GROUP BY 1;
SELECT name, type, standing FROM sources WHERE standing='demoted';
SELECT m.story_id, st.n, st.nd, st.nt, substr(l.title,1,60), l.rung FROM st JOIN content l ON l.id=st.story_id JOIN m ON m.id=l.id WHERE st.first_d AND st.nt>0 AND st.newest > datetime('now','-7 days') LIMIT 30;
