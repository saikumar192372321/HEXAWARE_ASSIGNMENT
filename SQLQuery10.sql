
USE GenAI_Governance_DB;
GO

DECLARE @RequiredTables TABLE (TableName VARCHAR(100));

INSERT INTO @RequiredTables VALUES
('Department'),
('Users'),
('AI_Model'),
('Prompt_Template'),
('Tag'),
('Prompt_Tag'),
('Budget'),
('Usage_Event'),
('Violation');

SELECT
    R.TableName,
    CASE
        WHEN T.TABLE_NAME IS NOT NULL THEN 'CREATED'
        ELSE 'MISSING'
    END AS Table_Status
FROM @RequiredTables R
LEFT JOIN INFORMATION_SCHEMA.TABLES T
    ON R.TableName = T.TABLE_NAME
    AND T.TABLE_TYPE = 'BASE TABLE'
ORDER BY R.TableName;
GO
