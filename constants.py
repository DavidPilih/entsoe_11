#constants.py

import os


class Constants:
    """
    Holds constants that are used in the code.
    """

    NAVODILA_PATH = os.path.join("assets", "Navodila.pdf")

    PROFILE_DATA_PATH = os.path.join("Data", "HP_data.csv")

    EV_REFERENCE_EVENTS_PATH = os.path.join("Data", "EV_reference_events.csv")
    EV_CONSUMPTION_KWH_PER_100KM = 16.0
    EV_MAX_CHARGING_POWER_KW = 8.0
    EV_NOMINAL_CHARGING_POWER_KW = 8.0
    # Generični EV profil uporablja naravno, vendar ponovljivo razporeditev.
    # Razgibanost nastane z različnimi začetki, trajanjem in energijo sej.
    # V polnih 15-minutnih intervalih je moč stabilna pri 8 kW;
    # nižje vrednosti so dovoljene predvsem v prvem in zadnjem delnem intervalu.
    # Med začetkoma polnjenj praviloma niso več kot trije dnevi.
    # Več kilometrov poveča trajanje/pogostost polnjenja, ne polnilne moči.
    EV_MAX_DAYS_BETWEEN_CHARGES = 3
    EV_TARGET_AVERAGE_GAP_DAYS = 2.5
    EV_TYPICAL_SESSION_HOURS = 2.75
    # Stevilo polnilnih mest. Pri 1 se ohrani obstojeci domaci EV model; pri >1 se uporabi flotni model.
    EV_CHARGER_COUNT = 1

    USER_DATA_PATH = os.path.join("User data", "Place_holder.csv") #POTREBNO DATI KOT INPUT

    LOG_FILE_PATH = os.path.join("Logs", "log.txt")

    SE_FILE_PATH = os.path.join("Data", "Place_holder.csv")  #Potrebno spremeniti glede na referenčno stanje SE. Dodatno je treba v csv_loader prilagoditi skaliranje

    BSP_FILE_PATH = os.path.join("Data", "DayAhead_Entsoe_2024.csv")

    OUTPUT_FILE_PATH = os.path.join("output/Analizator_uporabnika_TESNO_HP.xlsx")

    BSP_FILE_PATH_2023 = os.path.join("Data","DayAhead_Entsoe_2023.csv")    
    BSP_FILE_PATH_2024  = os.path.join("Data","DayAhead_Entsoe_2024.csv")
    BSP_FILE_PATH_2025 = os.path.join("Data","DayAhead_Entsoe_2025.csv")


    #BSP_ALL_PARQUET = os.path.join("Data", "BSP_all.parquet")

    data_scaler = 1.00
    velikost_HEE = 20 #POTREBNO DODATI KOT INPUT 
    moc_HEE = 10.0  # Moč baterijskega hranilnika [kW]
    casovni_korak_h = 0.25  # 15-min interval v urah
    delovni_razpon = 0.8 # fiksno območje SoC 10-90 %
    BHEE_BACKUP_RESERVE_KWH = 0.0  # del uporabne kapacitete, nedostopen ekonomski optimizaciji
    izgube = 0.07 #za polnjenje/praznjenje 10%

    grid_charging_HEE = False

    peak_shave_status = False

    peak_shave_power = 5 

    # Opcijski zacetek obratovanja obstojece BHEE (ISO timestamp).
    # None pomeni, da je baterija na voljo celo analizirano obdobje.
    BHEE_ACTIVE_FROM = None
    # Delež uporabnega območja, s katerim se pri delno-letni obstoječi BHEE
    # začne prvi aktivni interval. 0 ohranja zgodovinsko vedenje aplikacije.
    BHEE_INITIAL_USABLE_FRACTION = 0.0

    velikost_SE = 10 #POTREBNO DODATI KOT INPUT

    obracunska_moc = 10 # POTREBNO DATI KOT INPUT
    prikljucna_moc_Ken = 10.0
    uporabniska_skupina_Ken = 0
    ove_spte_skupina_Ken = 1
    ove_spte_znizani_Ken = False
    ken_optimizacijsko_leto = 2027

    obracunska_moc_price = 0.796 #Cena na enoto dogovorjene obracunske moci po starem omrezninskem sistemu

    vt_price = 0.124789602 #Cena dobavitelja
    vt_omreznina = 0.04308 #Stara cena omrežnine
    mt_price = 0.102850033
    mt_omreznina = 0.03311

    et_price = 0.11378        #samooskrba do 2025
    et_price_odkup = 0.098
    et_omreznina = 0.03973

    net_metering_price = 0.12412    #ECE net metering 
    net_metering_odkup = 0.06726

    fixed_price = 0.10255 #ZSROVE
    fixed_odkup = 0.098

    # Pogodba 100 % SPOT: prevzem = SPOT + pribitek, oddaja = SPOT - pribitek.
    # Vnos je namenoma v €/MWh, kot je zapisan v pogodbeni ponudbi.
    spot_surcharge_eur_mwh = 5.6

    prispevek_OVE_SPTO = 0.0000 #2.19296 #Prispevki in dajatve
    prispevek_EnU = 0.0008
    prispevek_DelOp = 0.00013
    trosarina = 0.001530

    fix_del_et = 1.69  #Fiksni del pavšalnih stroškov       #IZBIRO VT/MT - ET POTREBNO DODATI KOT INPUT  #PKO
    fix_del_vtmt = 0.89

    davek = 0.22        #Davek 22%

    cb_1_power = 6      #Dogovorjena obračunska moč v novem omrežninskem aktu
    cb_2_power = 6      
    cb_3_power = 6
    cb_4_power = 6      #POTREBNO DATI KOT INPUT
    cb_5_power = 6


    #Uporabniška skupina 0
    cb_1_power_price = 0.0                      #Cene za dogovorjene obračunske moči v novem omrežninskem aktu za Uporabniška skupina 0
    cb_2_power_price = 0.0
    cb_3_power_price = 0.0
    cb_4_power_price = 0.0
    cb_5_power_price = 0.0
        
    cb_1_energy_price = 0.0                     #Cene za prevzeto energijo v novem omrežninskem aktu za Uporabniška skupina 0
    cb_2_energy_price = 0.0             
    cb_3_energy_price = 0.0             
    cb_4_energy_price = 0.0             
    cb_5_energy_price = 0.0             

    #Uporabniška skupina 
    cb_1_power_price_UO0 = 3.23942#3.82301 #3.42250 #3.61324      #Cene za dogovorjene obračunske moči v novem omrežninskem aktu za Uporabniška skupina 1
    cb_2_power_price_UO0 = 1.86803 #0.91224 #0.88240
    cb_3_power_price_UO0 = 0.68853 #0.16297 #0.19137      #Cene so vzete iz:    https://www.uro.si/prenova-omre%C5%BEnine/tarifne-postavke
    cb_4_power_price_UO0 = 0.17385 #0.00407 #0.01316
    cb_5_power_price_UO0 = 0.00544 #0.00000 #0.00000
        
    cb_1_energy_price_UO0 = 0.02174 #0.01988 #0.01958     #Cene za prevzeto energijo v novem omrežninskem aktu za Uporabniška skupina 1
    cb_2_energy_price_UO0 = 0.02114 #0.01833 #0.01844
    cb_3_energy_price_UO0 = 0.01969 #0.01809 #0.01837
    cb_4_energy_price_UO0 = 0.01626 #0.01855 #0.01838
    cb_5_energy_price_UO0 = 0.01886 #0.01873 #0.01847

    #Uporabniška skupina 1
    cb_1_power_price_UO1 = 4.04644 #5.23131 #3.75969 #4.90409               #Cene za dogovorjene obračunske moči v novem omrežninskem aktu za Uporabniška skupina 1
    cb_2_power_price_UO1 = 2.56402 #1.37830 #1.05262
    cb_3_power_price_UO1 = 0.65238 #0.18405 #0.12837
    cb_4_power_price_UO1 = 0.10021 #0.00150 #0.00000
    cb_5_power_price_UO1 = 0.00184 #0.00000 #0.00000
        
    cb_1_energy_price_UO1 = 0.01407 #0.01531 #0.01282     #Cene za prevzeto energijo v novem omrežninskem aktu za Uporabniška skupina 1
    cb_2_energy_price_UO1 = 0.01550 #0.01455 #0.01216
    cb_3_energy_price_UO1 = 0.01270 #0.01426 #0.01186
    cb_4_energy_price_UO1 = 0.01275 #0.01410 #0.01164
    cb_5_energy_price_UO1 = 0.00906 #0.01427 #0.01175



    fex = 0.9       #Količnik obračuna stroškov v novem omrežninskem aktu (Naj bi se povečal vsaki dve leti -> 1.05 -> 1.20[max])

    cb_1_power_HSE = 6      #Dogovorjena obračunska moč v novem omrežninskem aktu za izračun po novem HSE modelu
    cb_2_power_HSE = 6      
    cb_3_power_HSE = 6
    cb_4_power_HSE = 6      #POTREBNO DATI KOT INPUT
    cb_5_power_HSE = 6

    cb_1_power_Dyn = 6      #Dogovorjena obračunska moč v novem omrežninskem aktu za izračun po Dinamičnem ceniku
    cb_2_power_Dyn = 6      
    cb_3_power_Dyn = 6
    cb_4_power_Dyn = 6      #POTREBNO DATI KOT INPUT
    cb_5_power_Dyn = 6

    cb_1_power_Fix = 6      #Dogovorjena obračunska moč v novem omrežninskem aktu za izračun po Fiksnem ceniku
    cb_2_power_Fix = 6      
    cb_3_power_Fix = 6
    cb_4_power_Fix = 6      #POTREBNO DATI KOT INPUT
    cb_5_power_Fix = 6

    limita_prevzem = 10.0
    limita_oddaja = 10.0

    entsoe_country = 'SI'

    username = "admin"

    password = "adminjeadmin"
