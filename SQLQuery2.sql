
IF DB_ID('GenAI_Governance_DB') IS NULL
BEGIN
    CREATE DATABASE GenAI_Governance_DB;
END;
GO

USE GenAI_Governance_DB;
GO

SELECT
    DB_NAME() AS DatabaseName,
    GETDATE() AS CreatedDate;
GO
