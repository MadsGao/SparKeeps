-- Snapshot insertion order once so equal timestamps survive VACUUM and restarts.
ALTER TABLE contents ADD COLUMN receipt_seq INTEGER;
UPDATE contents SET receipt_seq=rowid;
CREATE INDEX contents_receipt_seq ON contents(receipt_seq);
CREATE TRIGGER contents_receipt AFTER INSERT ON contents
BEGIN
  UPDATE contents SET receipt_seq=(SELECT coalesce(max(receipt_seq),0)+1 FROM contents)
  WHERE id=NEW.id;
END;
