// MPCP_STPL_GDR: the STPL Good Dispatch Register in the MPCP standard upload format (plan C.0, OD-DM2).
//
// How to use (about 15 minutes, once):
//  1. In the workbook that already has Report_STPL_GDR, add a sheet "MPCP maps" with three Excel tables
//     (Insert > Table, then name each table in Table Design > Table Name):
//       MPCP_CP_Map      columns: Measure | CP_Ref
//                        rows:    Dispatch | <your MPCP dispatch CP ref>
//                                 Receipt  | <your MPCP receipt CP ref>
//       MPCP_Sector_Map  columns: NAV_Segment | Sector_Code
//                        one row per NAV location suffix, e.g. BT | WhBAT,  LU | WhLUBE,  PV | WhPV,  CV | WhCV
//                        (Sector_Code must be a code from MPCP > Sectors; SCV and any other suffix need a row too)
//       MPCP_Emp_Map     columns: Branch_Code | CP_Ref | Emp_Code
//                        who is accountable for each CP at each branch (Branch_Code = the part of the
//                        NAV Location Code before the first "-", e.g. BIR, NPJ; it must exist in MPCP > Locations)
//  2. Power Query Editor > New Source > Blank Query > Advanced Editor, paste this whole file, name the query
//     MPCP_STPL_GDR.
//  3. Check the two settings in step 1 below against Report_STPL_GDR's column list.
//  4. Close & Load To... > Table > New worksheet. MPCP reads that worksheet table (or File > Save As > CSV UTF-8).
//  5. Run the probe before the first upload:
//       python tools/probe_dataset.py <file> --table MPCP_STPL_GDR --definition docs/datasets/stpl_gdr.json --dept logistics --strict
//     Exit 0 means MPCP would accept every row. Otherwise it lists each value to fix, with the fix.
//
// The StatusMap below is the classification the owner decided to do in Power Query (OD-DM4).
// Its rows are SUGGESTIONS: confirm or change each one before the first import. A label that is
// not in the map gives a blank Status, which MPCP rejects (it never guesses a status).
let
    // ---- 1. Settings: confirm once ----
    DocNoColumn   = "No_",        // GDR document number column in Report_STPL_GDR
    DocLineColumn = "Line No_",   // GDR line number column; the probe's duplicate check confirms the key
    Company       = "STPL",

    StatusMap = #table(type table [Raw = text, Status = text], {
        {"C", "C"},
        {"NC", "NC"},
        {"C Pending Dispatch", "PENDING"},   // not yet dispatched, still within the allowed days
        {"NC Pending Dispatch", "NC"},       // not yet dispatched, allowed days already passed
        {"C In Transit", "PENDING"},         // dispatched, not yet received, still within the allowed days
        {"NC In Transit", "NC"},             // dispatched, not yet received, allowed days already passed
        {"Pending Dispatch", "PENDING"}      // receipt cannot be measured before dispatch
    }),

    CpMap     = Excel.CurrentWorkbook(){[Name = "MPCP_CP_Map"]}[Content],
    SectorMap = Excel.CurrentWorkbook(){[Name = "MPCP_Sector_Map"]}[Content],
    EmpMap    = Excel.CurrentWorkbook(){[Name = "MPCP_Emp_Map"]}[Content],
    Range     = Excel.CurrentWorkbook(){[Name = "ReportRange"]}[Content],
    WindowFrom = Date.ToText(Date.From(Range{0}[StartDate]), "yyyy-MM-dd"),
    WindowTo   = Date.ToText(Date.From(Range{0}[EndDate]), "yyyy-MM-dd"),

    // ---- 2. Only the columns MPCP needs (drivers' phone numbers and the rest are dropped here) ----
    Source  = Report_STPL_GDR,
    Kept    = Table.SelectColumns(Source, {DocNoColumn, DocLineColumn, "Posted Invoice_ Shipment Date",
                                           "Location Code", "Dispatch_Compliance", "Receipt_Compliance"}),
    Renamed = Table.RenameColumns(Kept, {{DocNoColumn, "Doc_No"}, {DocLineColumn, "Doc_Line"},
                                         {"Posted Invoice_ Shipment Date", "EventDateValue"},
                                         {"Dispatch_Compliance", "Dispatch"}, {"Receipt_Compliance", "Receipt"}}),

    // ---- 3. One row per document line per CP (C.0) ----
    Unpivoted = Table.Unpivot(Renamed, {"Dispatch", "Receipt"}, "Measure", "Raw_Status"),

    WithCp     = Table.ExpandTableColumn(
                     Table.NestedJoin(Unpivoted, {"Measure"}, CpMap, {"Measure"}, "cp", JoinKind.LeftOuter),
                     "cp", {"CP_Ref"}),
    WithBranch = Table.AddColumn(WithCp, "Branch_Code",
                     each Text.Upper(Text.BeforeDelimiter([Location Code], "-")), type text),
    WithSeg    = Table.AddColumn(WithBranch, "NAV_Segment",
                     each Text.AfterDelimiter([Location Code], "-", 1), type text),
    WithSector = Table.ExpandTableColumn(
                     Table.NestedJoin(WithSeg, {"NAV_Segment"}, SectorMap, {"NAV_Segment"}, "sec", JoinKind.LeftOuter),
                     "sec", {"Sector_Code"}),
    WithEmp    = Table.ExpandTableColumn(
                     Table.NestedJoin(WithSector, {"Branch_Code", "CP_Ref"}, EmpMap, {"Branch_Code", "CP_Ref"},
                                      "emp", JoinKind.LeftOuter),
                     "emp", {"Emp_Code"}),
    WithStatus = Table.ExpandTableColumn(
                     Table.NestedJoin(WithEmp, {"Raw_Status"}, StatusMap, {"Raw"}, "st", JoinKind.LeftOuter),
                     "st", {"Status"}),

    // ---- 4. Standard columns, dates as ISO text (C.10 E12) ----
    WithCompany = Table.AddColumn(WithStatus, "Company", each Company, type text),
    WithDate    = Table.AddColumn(WithCompany, "Event_Date",
                      each Date.ToText(Date.From([EventDateValue]), "yyyy-MM-dd"), type text),
    WithLine    = Table.TransformColumns(WithDate, {{"Doc_Line", each Text.From(_), type text},
                                                    {"Doc_No", each Text.From(_), type text}}),
    WithFrom    = Table.AddColumn(WithLine, "Window_From", each WindowFrom, type text),
    WithTo      = Table.AddColumn(WithFrom, "Window_To", each WindowTo, type text),
    Result      = Table.SelectColumns(WithTo, {"Company", "Doc_No", "Doc_Line", "CP_Ref", "Emp_Code", "Event_Date",
                                               "Branch_Code", "Sector_Code", "Status", "Raw_Status",
                                               "Window_From", "Window_To"})
in
    Result
