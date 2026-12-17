
CREATE DATABASE GenAI_Governance_DB;
GO

USE GenAI_Governance_DB;
GO

-- 1. DEPARTMENT TABLE
CREATE TABLE Department (
    Department_ID INT IDENTITY(1,1) PRIMARY KEY,
    Department_Name VARCHAR(100) NOT NULL UNIQUE,
    Department_Description VARCHAR(250)
);

-- 2. USERS TABLE
CREATE TABLE Users (
    User_ID INT IDENTITY(1,1) PRIMARY KEY,
    User_Name VARCHAR(100) NOT NULL,
    Email VARCHAR(150) NOT NULL UNIQUE,
    Role VARCHAR(50) NOT NULL,
    Department_ID INT NOT NULL,
    FOREIGN KEY (Department_ID)
        REFERENCES Department(Department_ID)
);

-- 3. AI MODEL TABLE
CREATE TABLE AI_Model (
    Model_ID INT IDENTITY(1,1) PRIMARY KEY,
    Model_Name VARCHAR(100) NOT NULL UNIQUE,
    Provider VARCHAR(100),
    Price_Per_1000_Tokens DECIMAL(12,4) NOT NULL,
    Approval_Status VARCHAR(20) NOT NULL
        CHECK (Approval_Status IN ('Approved','Rejected','Pending'))
);

-- 4. PROMPT TEMPLATE TABLE
CREATE TABLE Prompt_Template (
    Prompt_ID INT IDENTITY(1,1) PRIMARY KEY,
    Prompt_Name VARCHAR(150) NOT NULL,
    Prompt_Content VARCHAR(MAX) NOT NULL,
    Created_By INT NOT NULL,
    Approval_Status VARCHAR(20) NOT NULL
        CHECK (Approval_Status IN ('Draft','InReview','Approved','Retired')),
    Created_Date DATETIME2 DEFAULT SYSDATETIME(),
    FOREIGN KEY (Created_By) REFERENCES Users(User_ID)
);

-- 5. TAG TABLE
CREATE TABLE Tag (
    Tag_ID INT IDENTITY(1,1) PRIMARY KEY,
    Tag_Name VARCHAR(100) NOT NULL UNIQUE
);

-- 6. PROMPT_TAG JUNCTION TABLE
CREATE TABLE Prompt_Tag (
    Prompt_ID INT NOT NULL,
    Tag_ID INT NOT NULL,
    PRIMARY KEY (Prompt_ID, Tag_ID),
    FOREIGN KEY (Prompt_ID) REFERENCES Prompt_Template(Prompt_ID),
    FOREIGN KEY (Tag_ID) REFERENCES Tag(Tag_ID)
);

-- 7. BUDGET TABLE
CREATE TABLE Budget (
    Budget_ID INT IDENTITY(1,1) PRIMARY KEY,
    Department_ID INT NOT NULL,
    Budget_Month DATE NOT NULL,
    Monthly_Budget DECIMAL(12,2) NOT NULL,
    UNIQUE (Department_ID, Budget_Month),
    CHECK (Monthly_Budget > 0),
    FOREIGN KEY (Department_ID) REFERENCES Department(Department_ID)
);

-- 8. USAGE EVENT TABLE
CREATE TABLE Usage_Event (
    Usage_ID INT IDENTITY(1,1) PRIMARY KEY,
    User_ID INT NOT NULL,
    Model_ID INT NOT NULL,
    Prompt_ID INT NOT NULL,
    Tokens_Used INT NOT NULL,
    Usage_Cost DECIMAL(12,4) NOT NULL,
    Usage_Date DATETIME2 DEFAULT SYSDATETIME(),
    FOREIGN KEY (User_ID) REFERENCES Users(User_ID),
    FOREIGN KEY (Model_ID) REFERENCES AI_Model(Model_ID),
    FOREIGN KEY (Prompt_ID) REFERENCES Prompt_Template(Prompt_ID),
    CHECK (Tokens_Used > 0),
    CHECK (Usage_Cost >= 0)
);

-- 9. VIOLATION TABLE
CREATE TABLE Violation (
    Violation_ID INT IDENTITY(1,1) PRIMARY KEY,
    Usage_ID INT NOT NULL,
    Violation_Type VARCHAR(100) NOT NULL,
    Violation_Description VARCHAR(500),
    Violation_Status VARCHAR(20) DEFAULT 'Open'
        CHECK (Violation_Status IN ('Open','Closed')),
    Resolution_Note VARCHAR(500),
    Resolved_By INT,
    Created_Date DATETIME2 DEFAULT SYSDATETIME(),
    Resolved_Date DATETIME2,
    FOREIGN KEY (Usage_ID) REFERENCES Usage_Event(Usage_ID),
    FOREIGN KEY (Resolved_By) REFERENCES Users(User_ID)
);
GO

PRINT 'ALL 9 PROJECT TABLES CREATED SUCCESSFULLY';
GO
