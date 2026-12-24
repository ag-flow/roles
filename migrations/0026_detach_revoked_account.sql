-- Migration 0026 : un compte révoqué se détache des chaînes et des téléchargements
-- qu'il a servis. Sans cela, la base refusait de le supprimer.

ALTER TABLE sources
    DROP CONSTRAINT IF EXISTS sources_credentials_fk,
    ADD CONSTRAINT sources_credentials_fk
        FOREIGN KEY (credentials_id) REFERENCES user_credentials(id) ON DELETE SET NULL;

ALTER TABLE scraping_jobs
    DROP CONSTRAINT IF EXISTS scraping_jobs_credentials_fk,
    ADD CONSTRAINT scraping_jobs_credentials_fk
        FOREIGN KEY (credentials_id) REFERENCES user_credentials(id) ON DELETE SET NULL;
