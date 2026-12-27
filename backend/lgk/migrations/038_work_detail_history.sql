CREATE TRIGGER history_work_documents_insert AFTER INSERT ON work_ai_documents
BEGIN INSERT INTO history_changes(kind,id) VALUES('work',NEW.content_id); END;
CREATE TRIGGER history_work_documents_update AFTER UPDATE ON work_ai_documents
BEGIN
    INSERT INTO history_changes(kind,id) VALUES('work',OLD.content_id);
    INSERT INTO history_changes(kind,id) VALUES('work',NEW.content_id);
END;
CREATE TRIGGER history_work_documents_delete AFTER DELETE ON work_ai_documents
BEGIN INSERT INTO history_changes(kind,id) VALUES('work',OLD.content_id); END;
