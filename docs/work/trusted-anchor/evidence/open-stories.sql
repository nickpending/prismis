.mode column
.headers on
WITH m AS (SELECT c.id, c.story_id, c.fetched_at, coalesce(s.standing,'')='demoted' d FROM content c LEFT JOIN sources s ON s.id=c.source_id WHERE c.story_id IS NOT NULL),
st AS (SELECT story_id, count(*) n, sum(d) nd, sum(1-d) nt, max(datetime(fetched_at)) newest, (SELECT d FROM m f WHERE f.story_id=m.story_id ORDER BY datetime(fetched_at), id LIMIT 1) first_d FROM m GROUP BY story_id)
SELECT substr(st.story_id,1,8) story, n rows, nd demoted, nt trusted, first_d first_is_demoted, substr(l.title,1,70) lead FROM st JOIN content l ON l.id=st.story_id WHERE newest > datetime('now','-7 days') AND n>1 AND nd>0 ORDER BY nd DESC;
