import sys, pandas as pd
from pathlib import Path
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
G, C = "Y", "N"   # GUESS flag: Y = assumption
T = {}

T["T001_company_codes"] = pd.DataFrame([
 ["FR01","Helixa Aerospace SAS","Toulouse","FR","EUR","HXCA","HX00",C],
 ["US01","Helixa Aerospace Inc.","Wichita","US","USD","HXCA","HX00",C]],
 columns=["BUKRS","BUTXT","ORT01","LAND1","WAERS","KTOPL","KOKRS","GUESS"])

T["T001W_plants"] = pd.DataFrame([
 ["FR10","Helixa Toulouse","FR01","Toulouse","FR",72,G],
 ["US10","Helixa Wichita","US01","Wichita, KS","US",41,G]],
 columns=["WERKS","NAME1","BUKRS","ORT01","LAND1","FTE","GUESS"])

T["programs"] = pd.DataFrame([
 ["SL200","SkyLiner 200","Single-aisle airliner (fictional)",G],
 ["WB9","WideBody 9","Wide-body airliner (fictional)",G],
 ["BJ7","BizJet 7","Business jet (fictional)",G]],
 columns=["PROGRAM","NAME","DESCRIPTION","GUESS"])

cc = [
 ("410100","FR01","Usinage 5 axes","P","Responsable atelier usinage",16),
 ("410200","FR01","Usinage 3 axes et tournage","P","Responsable atelier usinage",7),
 ("410300","FR01","Traitement de surface","P","Responsable traitement de surface",4),
 ("410400","FR01","Assemblage","P","Responsable assemblage",5),
 ("420100","FR01","Maintenance","S","Responsable maintenance",6),
 ("420200","FR01","Qualité et CND","S","Responsable qualité",8),
 ("420300","FR01","Méthodes / industrialisation","S","Responsable méthodes",5),
 ("430100","FR01","Logistique et magasin","S","Responsable logistique",7),
 ("490100","FR01","Direction usine","A","Directeur d'usine",3),
 ("490200","FR01","Finance et contrôle de gestion","A","DAF",5),
 ("490300","FR01","Ressources humaines","A","RRH",3),
 ("490400","FR01","Informatique","A","Responsable IT",3),
 ("510100","US01","Machining 5-axis","P","Machining manager",11),
 ("510200","US01","Machining 3-axis","P","Machining manager",6),
 ("510300","US01","Surface treatment","P","Surface treatment lead",4),
 ("520100","US01","Maintenance","S","Maintenance manager",4),
 ("520200","US01","Quality and NDT","S","Quality manager",6),
 ("530100","US01","Logistics and warehouse","S","Logistics manager",5),
 ("590100","US01","Plant management and finance","A","Plant controller",5)]
T["CSKS_CSKT_cost_centers"] = pd.DataFrame(
 [("HX00",k,"01.01.2020","31.12.9999",b,cat,role,txt,C) for k,b,txt,cat,role,_ in cc],
 columns=["KOKRS","KOSTL","DATAB","DATBI","BUKRS","KOSAR","VERAK","KTEXT","GUESS"])

acc = [("701000","Sales of finished goods","Revenue","N"),("706000","Services sold (repairs, NRE)","Revenue","N"),
 ("601000","Raw material purchases","Primary cost","Y"),("602100","Consumables (tools, chemicals)","Primary cost","Y"),
 ("603100","Change in raw material stock","Primary cost","N"),("606100","Energy (electricity, gas)","Primary cost","Y"),
 ("606300","Small equipment","Primary cost","Y"),("611000","Subcontracting (heat treatment, NDT)","Primary cost","Y"),
 ("613200","Rent","Primary cost","Y"),("615200","Maintenance and repairs","Primary cost","Y"),
 ("622600","Fees and consulting","Primary cost","Y"),("625100","Travel","Primary cost","Y"),
 ("626000","Telecom and IT services","Primary cost","Y"),("641000","Salaries","Primary cost","N"),
 ("645000","Social charges","Primary cost","N"),("681100","Depreciation","Primary cost","N"),
 ("666000","FX losses","Financial","N"),("766000","FX gains","Financial","N"),
 ("943000","Activity allocation (machine hours)","Secondary cost","N"),("944000","Overhead assessment","Secondary cost","N")]
T["SKA1_SKAT_accounts"] = pd.DataFrame([("HXCA",a,t,typ,ap,G) for a,t,typ,ap in acc],
 columns=["KTOPL","SAKNR","TXT50","ACCOUNT_TYPE","SMART_AP_POSTING","GUESS"])

mat = [ # MATNR, MTART, MAKTX, MEINS, PROGRAM
 ("HX-1001","FERT","Wing-to-pylon bracket, titanium","EA","SL200"),
 ("HX-1002","FERT","Fuselage frame fitting","EA","SL200"),
 ("HX-1003","FERT","Actuator housing","EA","WB9"),
 ("HX-1004","FERT","Landing-gear door hinge assembly","EA","WB9"),
 ("HX-2001","HALB","Hinge arm (sub-part of HX-1004)","EA","WB9"),
 ("HX-1101","FERT","Wing spar fitting","EA","BJ7"),
 ("HX-1102","FERT","Seat track segment, titanium","EA","SL200"),
 ("RM-TI64-BAR","ROH","Ti-6Al-4V bar","KG",""),("RM-AL7050-PL","ROH","Al 7050-T7451 plate","KG",""),
 ("RM-AL2024-PL","ROH","Al 2024-T351 plate","KG",""),("RM-IN718-BAR","ROH","Inconel 718 bar","KG",""),
 ("PP-FAST-KIT","ROH","Fastener kit (hinge assembly)","EA",""),
 ("CS-TOOLS","HIBE","Carbide cutting tools (expensed)","EA",""),("CS-CHEM","HIBE","Anodising / passivation chemicals","L","")]
T["MARA_materials"] = pd.DataFrame([m+(G,) for m in mat],
 columns=["MATNR","MTART","MAKTX","MEINS","PROGRAM","GUESS"])

# valuation: BWKEY, MATNR, STPRS, PEINH, WAERS, SELLING_PRICE
val = [("FR10","RM-TI64-BAR",38.00),("US10","RM-TI64-BAR",42.00),("FR10","RM-AL7050-PL",9.50),("US10","RM-AL7050-PL",10.50),
 ("FR10","RM-AL2024-PL",7.00),("FR10","RM-IN718-BAR",55.00),("FR10","PP-FAST-KIT",85.00),
 ("FR10","CS-TOOLS",120.00),("US10","CS-TOOLS",130.00),("FR10","CS-CHEM",14.00),("US10","CS-CHEM",15.00)]
T["MBEW_valuation"] = pd.DataFrame([(w,m,p,1,"EUR" if w=="FR10" else "USD",None,G) for w,m,p in val],
 columns=["BWKEY","MATNR","STPRS","PEINH","WAERS","SELLING_PRICE","GUESS"])
# finished goods: std price computed below, selling price given
fg = {"HX-1001":("FR10",1650),"HX-1002":("FR10",720),"HX-1003":("FR10",1750),"HX-1004":("FR10",1050),
      "HX-2001":("FR10",None),"HX-1101":("US10",1050),"HX-1102":("US10",780)}

bom = [("HX-1001","RM-TI64-BAR",9.0,"KG"),("HX-1002","RM-AL7050-PL",14.0,"KG"),("HX-1003","RM-IN718-BAR",6.0,"KG"),
 ("HX-1004","HX-2001",2,"EA"),("HX-1004","PP-FAST-KIT",1,"EA"),("HX-2001","RM-AL2024-PL",4.5,"KG"),
 ("HX-1101","RM-AL7050-PL",18.0,"KG"),("HX-1102","RM-TI64-BAR",5.0,"KG")]
T["STKO_STPO_bom"] = pd.DataFrame([(p,fg[p][0],"0010" if i==0 or bom[i-1][0]!=p else "0020",c,q,u,G) for i,(p,c,q,u) in enumerate(bom)],
 columns=["MATNR","WERKS","POSNR","IDNRK","MENGE","MEINS","GUESS"])

wc = [("FR-5AX","FR10","5-axis machining",6,"410100",145),("FR-3AX","FR10","3-axis machining",2,"410200",95),
 ("FR-TRN","FR10","CNC turning",1,"410200",105),("FR-SURF","FR10","Surface treatment line",1,"410300",85),
 ("FR-NDT","FR10","Penetrant / ultrasonic inspection",2,"420200",110),("FR-ASSY","FR10","Assembly benches",3,"410400",70),
 ("US-5AX","US10","5-axis machining",3,"510100",160),("US-3AX","US10","3-axis machining",2,"510200",105),
 ("US-SURF","US10","Surface treatment line",1,"510300",90),("US-NDT","US10","Inspection",1,"520200",120)]
T["CRHD_work_centers"] = pd.DataFrame([(a,w,t,n,k,r,"EUR" if w=="FR10" else "USD",320,0.80,n*320,G) for a,w,t,n,k,r in wc],
 columns=["ARBPL","WERKS","KTEXT","MACHINES","KOSTL","RATE_PER_HOUR","WAERS","HOURS_PER_MACHINE_MONTH","TARGET_EFFICIENCY","CAPACITY_HOURS_MONTH","GUESS"])

rt = {"HX-1001":[("5AX",3.5),("SURF",0.3),("NDT",0.4),("ASSY",0.5)],"HX-1002":[("5AX",2.0),("SURF",0.4),("NDT",0.2)],
 "HX-1003":[("TRN",2.5),("5AX",2.0),("NDT",0.5)],"HX-2001":[("3AX",1.2),("SURF",0.2)],"HX-1004":[("NDT",0.3),("ASSY",1.5)],
 "HX-1101":[("5AX",2.8),("SURF",0.5),("NDT",0.3)],"HX-1102":[("3AX",1.6),("NDT",0.2)]}
rows=[]
for m,ops in rt.items():
    w=fg[m][0]; pre="FR-" if w=="FR10" else "US-"
    for i,(o,h) in enumerate(ops): rows.append((m,w,f"{(i+1)*10:04d}",pre+o,h,"H",G))
T["PLKO_PLPO_routings"] = pd.DataFrame(rows, columns=["MATNR","WERKS","VORNR","ARBPL","VGW01","VGE01","GUESS"])

# standard cost roll-up: material + machine hours, scrap 3%
rate = {a:r for a,_,_,_,_,r in wc}; price={(w,m):p for w,m,p in val}
def std(m):
    w=fg[m][0]; mc=0
    for p,c,q,u in bom:
        if p==m: mc += q*(std(c) if c in fg else price[(w,c)])
    hc = sum(h*rate[(("FR-" if w=="FR10" else "US-")+o)] for o,h in rt[m])
    return round((mc+hc)*1.03,2)
for m,(w,sp) in fg.items():
    T["MBEW_valuation"].loc[len(T["MBEW_valuation"])] = (w,m,std(m),1,"EUR" if w=="FR10" else "USD",sp,G)

sup = [("0000100001","Alpine Titane SA","FR","EUR","RM-TI64-BAR","601000"),
 ("0000100002","Nordal Aluminium","FR","EUR","RM-AL7050-PL;RM-AL2024-PL","601000"),
 ("0000100003","Ferrox Alloys","DE","EUR","RM-IN718-BAR","601000"),
 ("0000100004","Fixavia Fasteners","FR","EUR","PP-FAST-KIT","601000"),
 ("0000100005","Carbitec Tools","FR","EUR","CS-TOOLS","602100"),
 ("0000100006","Chemisurf","FR","EUR","CS-CHEM","602100"),
 ("0000100007","ThermoTreat","FR","EUR","heat treatment, external NDT","611000"),
 ("0000200001","Alpine Titane USA","US","USD","RM-TI64-BAR","601000"),
 ("0000200002","Nordal Aluminum Inc.","US","USD","RM-AL7050-PL","601000"),
 ("0000200003","Carbitec Tools USA","US","USD","CS-TOOLS","602100")]
T["LFA1_suppliers_PLACEHOLDER"] = pd.DataFrame([s+(G,) for s in sup],
 columns=["LIFNR","NAME1","LAND1","WAERS","SUPPLIES","DEFAULT_ACCOUNT","GUESS"])

# volumes 2027 with seasonality
base = {"HX-1001":140,"HX-1002":400,"HX-1003":60,"HX-1004":90,"HX-1101":250,"HX-1102":300}
sfr = {8:0.60,12:0.85}; sus = {7:0.90,12:0.85}
rows=[]
for m,v in base.items():
    w=fg[m][0]; s = sfr if w=="FR10" else sus; other=(12-sum(s.values()))/(12-len(s))
    for p in range(1,13): rows.append((2027,f"{p:03d}",w,m,round(v*s.get(p,other)),"EA",G))
T["drv_sales_volume_2027"] = pd.DataFrame(rows, columns=["GJAHR","POPER","WERKS","MATNR","QTY","MEINS","GUESS"])

T["drv_headcount_2027"] = pd.DataFrame([(2027,k,b,n,G) for k,b,_,_,_,n in cc], columns=["GJAHR","KOSTL","BUKRS","FTE","GUESS"])

T["drv_parameters"] = pd.DataFrame([
 ("FR01","material_price_increase_2027",0.03,"ratio","601000, price variance"),
 ("US01","material_price_increase_2027",0.03,"ratio","601000, price variance"),
 ("FR01","hourly_rate_increase_2027",0.025,"ratio","943000, rate variance"),
 ("US01","hourly_rate_increase_2027",0.025,"ratio","943000, rate variance"),
 ("ALL","scrap_rate",0.03,"ratio","yield variance"),
 ("FR01","average_gross_salary",42000,"EUR/FTE/year","641000"),
 ("US01","average_gross_salary",62000,"USD/FTE/year","641000"),
 ("FR01","social_charge_rate",0.45,"ratio","645000"),
 ("US01","social_charge_rate",0.25,"ratio","645000"),
 ("ALL","energy_kwh_per_machine_hour",25,"kWh/h","606100"),
 ("FR01","energy_price",0.15,"EUR/kWh","606100"),
 ("US01","energy_price",0.10,"USD/kWh","606100"),
 ("ALL","fixed_cost_inflation_2027",0.025,"ratio","other primary costs (N-1 actual based)"),
 ("ALL","budget_rate_EURUSD_2027",1.15,"USD per EUR","US01 conversion, FX variance")],
 columns=["SCOPE","DRIVER","VALUE","UNIT","FEEDS"]).assign(GUESS=G)

# FX: approximate monthly EUR/USD averages; 2026 values are a smooth guess
avg25=[1.035,1.041,1.081,1.123,1.128,1.152,1.168,1.165,1.173,1.163,1.156,1.170]
avg26=[1.170,1.175,1.170,1.165,1.160,1.165,1.170,1.175,1.170,1.165,1.160,1.165]
rows=[]
for y,a in ((2025,avg25),(2026,avg26)):
    for p,r in enumerate(a,1):
        last = pd.Timestamp(y,p,1)+pd.offsets.MonthEnd(0)
        rows.append(("M","EUR","USD",last.strftime("%d.%m.%Y"),r,G))
        rows.append(("C","EUR","USD",last.strftime("%d.%m.%Y"),round(r+0.004*(-1)**p,4),G))
for y,r in ((2026,1.12),(2027,1.15)):
    rows.append(("P","EUR","USD",f"01.01.{y}",r,G))
T["TCURR_fx_rates"] = pd.DataFrame(rows, columns=["KURST","FCURR","TCURR","GDATU","UKURS","GUESS"])
T["TCURR_fx_rates"]["KURST_TEXT"] = T["TCURR_fx_rates"]["KURST"].map({"M":"monthly average","C":"month-end closing","P":"budget rate"})

for n,df in T.items(): df.to_csv(out/f"{n}.csv", index=False, encoding="utf-8")
xl = out/"helixa-reference-data.xlsx"
with pd.ExcelWriter(xl, engine="openpyxl") as w:
    readme = pd.DataFrame({"Sheet":list(T),"Rows":[len(d) for d in T.values()]})
    pd.DataFrame({"Helixa Aerospace reference data v0.1 (Phase 0)":[
      "GUESS = Y: an assumption made for this project.",
      "Keys are unpadded here; SAP extracts (Phase 1) pad accounts and cost centers to 10 digits.",
      "MBEW std price of finished goods = BOM material + routing hours x rate, +3% scrap."]}).to_excel(w,sheet_name="README",index=False)
    readme.to_excel(w,sheet_name="README",index=False,startrow=5)
    for n,df in T.items(): df.to_excel(w, sheet_name=n[:31], index=False)
    for ws in w.book.worksheets:
        for c in ws[1]: c.font=Font(bold=True,color="FFFFFF"); c.fill=PatternFill("solid",fgColor="1F3864")
        ws.freeze_panes="A2"
        for i,col in enumerate(ws.columns,1):
            ws.column_dimensions[get_column_letter(i)].width=min(45,max(10,max(len(str(c.value or "")) for c in col)+2))
print("\n".join(f"{n}: {len(d)}" for n,d in T.items()))
print(T["MBEW_valuation"].tail(7).to_string())
