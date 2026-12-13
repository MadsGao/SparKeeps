-- Older generic errors did not distinguish 403 from a login challenge.
-- Keep each receipt and never replay the request on account connection.
UPDATE jobs
SET state='failed', wait_account=NULL, error_code='ACCESS_UNCONFIRMED',
    error='上次未能读取作品，原因未确认。请打开原链接查看。', step=NULL
WHERE state='waiting' AND error_code='PLATFORM_VERIFICATION'
  AND kind IN ('submit','cover','process','video');
