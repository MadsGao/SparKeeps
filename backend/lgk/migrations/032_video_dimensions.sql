-- Intrinsic video dimensions only. Cover images may use a different crop.
ALTER TABLE contents ADD COLUMN video_width INTEGER;
ALTER TABLE contents ADD COLUMN video_height INTEGER;
