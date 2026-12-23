-- Open stories (newest member within 7 days) holding a member besides their lead, and all open stories.
SELECT count(*) FILTER (WHERE n > 1), count(*) FROM
 (SELECT story_id, count(*) n FROM content WHERE story_id IS NOT NULL
  GROUP BY story_id HAVING max(datetime(fetched_at)) > datetime('now','-7 days'));
