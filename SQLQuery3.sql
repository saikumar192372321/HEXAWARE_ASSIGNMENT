
-- ============================================
-- PROJECT: GenAI Usage Governance and
-- Prompt Library Hub
-- ============================================

IF DB_ID('GenAI_Governance_DB') IS NULL
BEGIN
    CREATE DATABASE GenAI_Governance_DB;
END;
GO

USE GenAI_Governance_DB;
GO

-- Create project overview table
IF OBJECT_ID('Project_Overview', 'U') IS NULL
BEGIN
    CREATE TABLE Project_Overview
    (
        Project_ID INT IDENTITY(1,1) PRIMARY KEY,
        Project_Name VARCHAR(200) NOT NULL,
        Project_Domain VARCHAR(100),
        Application_Type VARCHAR(100),
        Programming_Language VARCHAR(50),
        Database_Name VARCHAR(100),
        Developer VARCHAR(100),
        Project_Status VARCHAR(50),
        Description VARCHAR(1000)
    );
END;
GO

-- Insert project information
IF NOT EXISTS (SELECT 1 FROM Project_Overview)
BEGIN
    INSERT INTO Project_Overview
    (
        Project_Name,
        Project_Domain,
        Application_Type,
        Programming_Language,
        Database_Name,
        Developer,
        Project_Status,
        Description
    )
    VALUES
    (
        'GenAI Usage Governance and Prompt Library Hub',
        'Artificial Intelligence / Platform Engineering',
        'Console-Based Application',
        'Python 3.11+',
        'GenAI_Governance_DB',
        'Sai Kumar',
        'Development',
        'Enterprise GenAI governance system for managing departments, users, AI models, prompt approvals, usage costs, monthly budgets and policy violations.'
    );
END;
GO

-- Display project details
SELECT * FROM Project_Overview;
GO

-- Display planned database tables
SELECT
    'Department' AS Table_Name
UNION ALL SELECT 'Users'
UNION ALL SELECT 'AI_Model'
UNION ALL SELECT 'Prompt_Template'
UNION ALL SELECT 'Tag'
UNION ALL SELECT 'Prompt_Tag'
UNION ALL SELECT 'Budget'
UNION ALL SELECT 'Usage_Event'
UNION ALL SELECT 'Violation';
GO

-- Display project requirements
SELECT 'FR1' AS Requirement_ID,
       'Department, User and AI Model Management' AS Description
UNION ALL
SELECT 'FR2', 'Prompt Template Management and Approval'
UNION ALL
SELECT 'FR3', 'AI Usage Tracking and Cost Calculation'
UNION ALL
SELECT 'FR4', 'Monthly Department Budget Management'
UNION ALL
SELECT 'FR5', 'Policy Violation Detection and Resolution';
GO

PRINT 'GenAI Governance Hub Project Overview Created Successfully!';
GO
