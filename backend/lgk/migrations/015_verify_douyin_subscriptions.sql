ALTER TABLE contents ADD COLUMN subscription_verified INTEGER NOT NULL DEFAULT 1;

-- Earlier checks scanned page-wide links, including unrelated recommendations.
UPDATE contents SET subscription_verified=0
 WHERE platform='douyin' AND creator_id IS NOT NULL;
UPDATE creators SET last_success=NULL, next_check=0 WHERE platform='douyin';
