"""Read-only projection of Drilling3 report tables."""

WELLS = """
SELECT b.Id, b.WellCode, b.FieldName AS area, b.WellNo AS wellNo,
       r.RigNo AS rig, c.Name AS contractor, wt.Name AS wellType,
       b.Location AS location, b.Operator AS operator, b.Client AS client,
       b.UtmEast AS xutm, b.UtmNorth AS yutm, b.Latitude AS latitude,
       b.Longitude AS longitude, b.RTE AS rte, b.GLE AS gle,
       b.StartDate, b.SpudDate, b.EndDate, b.SpudTime AS spudTime
FROM Drill.BaseForm b
LEFT JOIN Drill.Rig r ON r.Id = b.RigId
LEFT JOIN BaseTable.RigContractor c ON c.Id = b.RigContractorId
LEFT JOIN BaseTable.WellType wt ON wt.Id = b.WellTypeId
ORDER BY b.Id
"""

# Each projection begins with its SQL identity, well foreign key, and raw dates.
# The source label is retained alongside the labels used by the RAG application.
SOURCES = (
    ("GeneralData", "DailyDepth", "HAS_DAILY_DEPTH", """
        SELECT v.SourceGeneralDataId AS Id, v.SourceBaseFormId AS BaseFormId,
               v.SourceDrillDate AS DrillDate, v.SourceCreatedDate AS CreatedDate,
               v.PreviousDepth AS fromPoint, v.PresentDepth AS toPoint,
               v.MorningDepth AS morningDepth, v.DepthDatumName AS depth_datum,
               v.FirstFormationId, v.FirstFormationName, v.FirstFormationAbbreviation,
               v.FirstFormationDepth, v.FirstLithologyId, v.FirstLithologyName,
               v.SecondFormationId, v.SecondFormationName, v.SecondFormationAbbreviation,
               v.SecondFormationDepth, v.SecondLithologyId, v.SecondLithologyName
        FROM dbo.OILAI_vw_DailyDepth v
    """),
    ("SummaryReport", "ReportSummary", "HAS_SUMMARY", """
        SELECT Id, BaseFormId, DrillDate, CreatedDate, DailySummary AS summary,
               SummaryDesc AS summaryDescription, NextDayPlan AS nextDayPlan
        FROM Drill.SummaryReport
    """),
    ("OperationReport", "OperationBlock", "HAS_OPERATION_BLOCK", """
        SELECT o.Id, o.BaseFormId, o.DrillDate, o.CreatedDate,
               o.FromTime AS start_time, o.ToTime AS end_time, o.RemarkDesc AS description,
               DATEDIFF(MINUTE, o.FromTime, o.ToTime)
                   + CASE WHEN o.ToTime < o.FromTime THEN 1440 ELSE 0 END AS duration_minutes,
               o.Comment AS comment, o.ActivityBreakDownId AS activity_id,
               a.ActivityPath AS activity_path, s.Name AS activity_status,
               c.ComapyName AS company
        FROM Drill.OperationReport o
        LEFT JOIN dbo.OILAI_vw_ActivityTaxonomy a ON a.SourceActivityBreakDownId = o.ActivityBreakDownId
        LEFT JOIN BaseTable.ActivityStatus s ON s.Id = o.ActivityStatusId
        LEFT JOIN BaseTable.Company c ON c.Id = o.CompanyId
    """),
    ("MudData", "MudProperties", "USED_MUD", """
        SELECT m.Id, m.BaseFormId, m.DrillDate, m.CreatedDate, t.MudName AS mudTypeName,
               m.MudWeightMin AS minWeight, m.MudWeightMax AS maxWeight, m.MFVIS AS viscosity,
               m.MudWeightRepTime AS reportedWeight, m.PH AS ph, m.CompleteLoss AS completeLoss,
               m.MudLossUnits AS mudLossUnitsCode
        FROM Drill.MudData m LEFT JOIN BaseTable.MudType t ON t.Id = m.MudTypeId
    """),
    ("MudFormationLoss", "FormationLoss", "HAS_FORMATION_LOSS", """
        SELECT Id, BaseFormId, DrillDate, CreatedDate, FormationLoss AS lossBbl,
               FormationLossHr AS lossTime, FormationLossMtr AS lossMetres
        FROM Drill.MudFormationLoss
    """),
    ("HydraulicBit", "BitRecord", "USED_BIT", """
        SELECT b.Id, b.BaseFormId, b.DrillDate, b.CreatedDate,
               CONVERT(varchar(12), b.BitTypeId) AS BitTypeCode, t.BitTypeName AS bitName,
               b.BitChangeIn AS FromPoint, b.BitChangeOut AS ToPoint,
               b.DrillTime AS drillTime, b.DrillMeter AS drilledMeters,
               b.RotaryTopDriveMin AS MinRPM, b.RotaryTopDriveMax AS MaxRPM, b.IADC AS iadc
        FROM Drill.HydraulicBit b LEFT JOIN BaseTable.BitType t ON t.Id = b.BitTypeId
    """),
    ("SurveyData", "SurveyStation", "HAS_SURVEY_STATION", """
        SELECT Id, BaseFormId, DrillDate, CreatedDate, MD, TVD, INCL, AZ, NS, EW, VS, DLS
        FROM Drill.SurveyData
    """),
    ("DirectionalData", "DirectionalSection", "HAS_DIRECTIONAL_SECTION", """
        SELECT Id, BaseFormId, DrillDate, CreatedDate, KOP, SideTrack, LengthCurveSection,
               LengthHorzSection, LengthKeepSection, PrevDrillDepth
        FROM Drill.DirectionalData
    """),
    ("BHA", "BHAComponent", "HAS_BHA_COMPONENT", """
        SELECT b.Id, b.BaseFormId, b.DrillDate, b.CreatedDate, b.BHAAssemblyId,
               b.BHAItemId, b.ItemOrder, b.ItemLength, b.ItemSerialNo, b.Description
        FROM Drill.BHA b
    """),
    ("CasingLiner", "CasingLinerSection", "HAS_CASING_LINER_SECTION", """
        SELECT c.Id, c.BaseFormId, c.DrillDate, c.CreatedDate, c.CompletionId, c.PipeTallySpecId,
               c.CasingLinerTypeId, c.Joint, c.Length, c.LinerLap, c.CollarLDCDepth, c.ShoeDepth,
               t.TypeName AS stringType,
               COALESCE(NULLIF(TRIM(spec.Od), ''), NULLIF(TRIM(p.Od), ''),
                        NULLIF(TRIM(f.SizeSt), ''), NULLIF(TRIM(f.Size), '')) AS stringSize,
               p.Grade AS pipeGrade, p.Weight AS pipeWeight
        FROM Drill.CasingLiner c
        LEFT JOIN BaseTable.CasingLinerType t ON t.Id = c.CasingLinerTypeId
        LEFT JOIN BaseTable.CasingLinerFeatures f ON f.Id = c.CasingLinerFeatureId
        LEFT JOIN BaseTable.PipeTallySpec p ON p.Id = c.PipeTallySpecId
        LEFT JOIN BaseTable.CompletionPipeSpec spec ON spec.Id = c.CompletionPipeSpecId
    """),
    ("CementJobResult", "CementJob", "HAS_CEMENT_JOB", """
        SELECT c.Id, c.BaseFormId, c.DrillDate, c.CreatedDate, t.JobType AS jobType,
               s.Size AS stringSize, c.CLDepth AS stringDepth, c.CementReturn AS cementReturn,
               c.CementHeightInsideCasing AS heightInsideCasing,
               c.CementHeightOnLinerLap AS heightOnLinerLap, c.CementLoss AS cementLoss,
               c.CementQualityShoeTrackLap AS cementQuality, c.PlugBump AS plugBump,
               c.BackFlow AS backFlow, c.JobFailed AS jobFailed, c.FailReason AS failReason
        FROM Drill.CementJobResult c
        LEFT JOIN BaseTable.CementJobType t ON t.Id = c.JobTypeId
        LEFT JOIN BaseTable.Size s ON s.Id = c.CLSizeID
    """),
    ("MorningTour", "MorningTourEntry", "HAS_MORNING_TOUR", """
        SELECT Id, BaseFormId, DrillDate, CreatedDate, Summary AS summary,
               MorningTourDesc AS description, PlannedOperations AS plannedOperations,
               FromTime AS start_time, ToTime AS end_time, ActivityBreakDownId AS activity_id
        FROM Drill.MorningTour
    """),
)
