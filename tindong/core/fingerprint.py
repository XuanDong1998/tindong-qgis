"""Nhận loại lớp và trường theo tên trường — dùng cho nhãn thông minh, kiểm tra lớp, Sổ nhóm, chia sẻ.

- Loại lớp: lô rừng, thửa đất, ranh hành chính, ô tiêu chuẩn, kết quả rà soát Forest and Parcel Toolkit, trích lục, đường giao thông,
  sông suối, điểm, khác — kèm độ tin cậy và lý do (trường nào khớp).
- Vai trò trường: tiểu khu, khoảnh, lô, diện tích, năm trồng, loài cây, chủ rừng, CCCD… (mở rộng bộ nhận của Trích lục).
- Trường cá nhân: theo tên (họ tên, vợ/chồng, năm sinh, CCCD, ngày cấp, SĐT, email, địa chỉ, mã GCN, tờ/thửa) và theo
  giá trị mẫu (chuỗi 9/12 chữ số, số điện thoại) — để che khi chia sẻ, không in mặc định, không ghi vào nhật ký.
- Dấu vân tay cấu trúc lớp: tên trường chuẩn hóa (bỏ dấu, chữ thường, bỏ ký tự phân cách) → nhớ nhãn theo cấu trúc.
Không phụ thuộc QGIS (trừ hàm layer_* ở cuối).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from .log import note as _log_note

TYPES = {
    "lo_rung": "Lô rừng",
    "thua_dat": "Thửa đất",
    "hanh_chinh": "Ranh hành chính",
    "otc": "Ô tiêu chuẩn",
    "td_ketqua": "Kết quả rà soát Forest and Parcel Toolkit",
    "trich_luc": "Trích lục (vùng / điểm đỉnh)",
    "giao_thong": "Đường giao thông",
    "thuy_he": "Sông suối, mặt nước",
    "quy_hoach": "Quy hoạch / phân loại rừng (3 loại rừng)",
    "duong_dong_muc": "Đường đồng mức, độ cao",
    "diem_chay": "Điểm cháy / điểm nóng (vệ tinh)",
    "eudr": "Vùng sản xuất EUDR (tệp khai báo)",
    "gps": "Dữ liệu GPS (điểm, vết)",
    "toa_do": "Điểm / bảng tọa độ",
    "bao_ton": "Khu bảo tồn",
    "diem": "Điểm",
    "khac": "Khác",
}

# vai trò → các tên chuẩn hóa (ưu tiên theo thứ tự)
ROLES = {
    "tk": ["tieukhu", "tk", "matk", "sotk", "tieu_khu"],
    "k": ["khoanh", "makhoanh", "sokhoanh", "kh"],
    "lo": ["lo", "malo", "solo", "lothua", "sohieulo", "lo_"],
    "lot_name": ["tenlo", "malorung", "maloquanly"],
    # số thứ tự / số hiệu lô (lớp có LO trống nhưng có STT) — không gồm STT_Ho (số hộ)
    "seq": ["sttlo", "stt", "sttmoi", "sttcu", "sohieu", "sothutu", "stttong", "sttvung"],
    "area": ["dientich", "dientichha", "dtha", "dt", "dtich", "area", "areaha", "shapearea", "dtlo", "dientichlo"],
    "area_doc": ["dientichsodo", "dtgcn", "dientichgcn", "dtsodo", "dientichgiay"],
    "year": ["namtrong", "namtr", "nam_trong", "namtrongrung", "ntrong"],
    "month": ["thangtrong", "thangtr"],
    "species": ["loaicay", "loai", "loaicaytrong", "caytrong", "sloai", "species", "sldlr", "loaicaychinh",
                "loaicayuuthe", "cayuuthe", "tenloai", "loaicaytr"],
    "owner": ["churung", "tenchurung", "chuho", "tenchu", "hoten", "chusudung", "chusd", "tenchusudung", "chudat",
              "tenchuho", "hotenchuho"],
    "idno": ["cccd", "socccd", "cmnd", "socmnd", "cmt", "cancuoc", "socancuoc", "sodinhdanh", "madinhdanh"],
    "birth": ["namsinh", "namsinhchu", "ngaysinh", "ns"],
    "village": ["thon", "thonlo", "thonthua", "ban", "lang", "xom", "ap", "tenthon"],
    "commune": ["xa", "tenxa", "xalo", "xathua", "maxa", "phuong"],
    "district": ["huyen", "tenhuyen", "mahuyen"],
    "province": ["tinh", "tentinh", "matinh"],
    "sheet": ["tobando", "sotobando", "soto", "to", "tobd"],
    "parcel": ["thuadat", "sothua", "thua", "sothuadat"],
    "landuse": ["mdsd", "mucdich", "loaidat", "mucdichsudung", "ldlr", "ldlr", "trangthai", "hientrang", "loairung",
                "maldlr", "malr"],
    "plot": ["otc", "maotc", "sootc", "sohieuotc", "oto", "ootc", "sooto"],
    "d13": ["d13", "d1_3", "dbh", "duongkinh"],
    "hvn": ["hvn", "chieucao", "h"],
    "name": ["ten", "name", "tensong", "tenduong", "tensuoi", "tenho", "tendiadanh"],
    "road_class": ["capduong", "loaiduong", "highway", "kieuduong", "capdg"],
    "water_class": ["loaisong", "waterway", "loaithuyhe"],
    "member": ["matv", "mathanhvien", "mahv", "mahoivien", "mafmu", "mafsc", "mahotv"],
    "fsc_year": ["namfsc", "namthamgia", "namvaonhom"],
    "status": ["trangthai", "trangthaima", "tinhtrang"],
    # trường bản đồ hiện trạng / kiểm kê rừng, quy hoạch, tọa độ, độ cao, thời gian
    "age_class": ["captuoi", "ctuoi", "captuoirung"],
    "age": ["tuoi", "tuoirung", "tuoicay"],
    "origin": ["nggocr", "nguongoc", "nguongocrung", "nggoc"],
    "plant_origin": ["nggocrt", "nguongoctrong"],
    "canopy": ["ktan", "kheptan", "dokheptan"],
    "purpose": ["malr3", "loairung3", "qh3lr", "chucnang", "mamdsd", "phanloairung", "loairungqh", "qhlr"],
    "volume": ["mgolo", "truluonglo", "truluong", "trluong", "mgo", "trluonggo"],
    "owner_code": ["machur", "machurung", "machu", "machuho"],
    "owner_type": ["dtuong", "doituong", "loaichu", "loaichurung", "dtuongsd"],
    "place": ["ddanh", "diadanh"],
    "old_lot": ["locu", "malocu", "solocu"],
    "x": ["toadox", "xbac", "xvn2000", "x", "toadobac", "xvn"],
    "y": ["toadoy", "ydong", "yvn2000", "y", "toadodong", "yvn"],
    "lon": ["kinhdo", "kd", "lon", "longitude", "long", "lng"],
    "lat": ["vido", "vd", "lat", "latitude"],
    "elev": ["docao", "elev", "elevation", "caodo", "z", "contour", "dongmuc", "duongdongmuc", "height"],
    "date": ["ngay", "date", "ngaychup", "thoigian", "acqdate", "ngayphathien", "time", "datetime"],
    "dispute": ["trchap", "tranhchap"],
    "tenure": ["quyensd", "quyensudung", "thoihansd", "thoihan"],
    "contract": ["khoan", "nhankhoan"],
}

# tên tiếng Việt của vai trò (hộp Nhận diện lớp, thanh gợi ý, thông tin lô đang chọn)
ROLE_NAMES = {
    "tk": "Tiểu khu", "k": "Khoảnh", "lo": "Lô", "lot_name": "Tên / mã lô", "seq": "Số thứ tự lô",
    "area": "Diện tích (hồ sơ)", "area_doc": "Diện tích trên giấy", "year": "Năm trồng", "month": "Tháng trồng",
    "species": "Loài cây", "owner": "Chủ rừng / chủ sử dụng", "idno": "Số CCCD", "birth": "Năm sinh",
    "village": "Thôn", "commune": "Xã", "district": "Huyện", "province": "Tỉnh", "sheet": "Tờ bản đồ",
    "parcel": "Số thửa", "landuse": "Trạng thái / loại đất", "plot": "Số hiệu ô tiêu chuẩn", "d13": "D1.3",
    "hvn": "Hvn", "name": "Tên", "road_class": "Cấp đường", "water_class": "Loại sông suối", "member": "Mã thành viên",
    "fsc_year": "Năm vào nhóm", "status": "Tình trạng", "age_class": "Cấp tuổi", "age": "Tuổi",
    "origin": "Nguồn gốc rừng", "plant_origin": "Nguồn gốc rừng trồng", "canopy": "Khép tán",
    "purpose": "Loại rừng theo mục đích (3 loại)", "volume": "Trữ lượng", "owner_code": "Mã chủ rừng",
    "owner_type": "Đối tượng chủ rừng", "place": "Địa danh", "old_lot": "Lô cũ", "x": "Tọa độ X (Bắc)",
    "y": "Tọa độ Y (Đông)", "lon": "Kinh độ", "lat": "Vĩ độ", "elev": "Độ cao", "date": "Ngày / thời gian",
    "dispute": "Tranh chấp", "tenure": "Quyền / thời hạn sử dụng", "contract": "Giao khoán",
}

# khớp gần đúng tên trường (sau khi chuẩn hóa) cho vai trò chưa nhận được bằng tên chính xác
FUZZY = {
    "tk": r"^(ma|so)?(tieukhu|tk)\d*$",
    "k": r"^(ma|so)?khoanh\d*$",
    "lo": r"^(ma|so)?lo(rung|quanly|ql)?\d*$",
    "area": r"^(dientich|dt|area|shapearea)(ha|m2|lo|gis|tt|thucte|bando|bd|tinh|hientrang|ht|kk|kiemke|giao|cn|"
            r"gcn|moi|cu)?\d*$|^s(ha|m2)$",
    "year": r"^(nam|ntr?)(trong|tr|trg)(rung|moi|cu)?\d*$|^plantyear$|^yearplant(ed)?$",
    "species": r"^(ten)?loai(cay|ct|caytrong|caychinh|cayuuthe)?\d*$|^cay(trong|chinh)?\d*$|^species$",
    "owner": r"^(ten|ho|hoten)?chu(rung|ho|dat|sudung|sd|quanly|ql)?(ten|moi|cu)?\d*$|^hoten",
    "commune": r"^(ten|ma)?(xa|phuong|xaphuong)(moi|cu)?$",
    "district": r"^(ten|ma)?huyen(cu)?$",
    "province": r"^(ten|ma)?tinh(moi|cu)?$",
    "village": r"^(ten)?(thon|ban|ap|xom|lang)(ban)?$",
}

# ---------------------------------------------------------------- tên trường của các nước khác
# Tên chuẩn hóa (bỏ dấu, chữ thường, bỏ ký tự phân cách) hay gặp trong dữ liệu rừng trồng, địa chính, hành chính bằng
# tiếng Anh, Indonesia / Malaysia, Philippines, Thái (phiên âm), Tây Ban Nha, Bồ Đào Nha, Pháp, Đức, Hà Lan, Ý.
# Đứng SAU tên Việt Nam (tên Việt Nam vẫn ưu tiên). Tên nhập nhằng giữa các nước không đưa vào: “particella” (Ý: tiểu
# khu rừng / thửa địa chính), “afdeling” (Hà Lan: phân khoảnh / Indonesia: phân trường), “plot” (ô mẫu / thửa đất),
# “height”, “hoehe”, “altura” (chiều cao cây / độ cao địa hình — để cho độ cao), “estado”, “state” (tỉnh / tình trạng).
# Quy ước tọa độ của plugin: X là Bắc, Y là Đông → northing là X, easting là Y.
INTL = {
    "tk": ["compartment", "compartmentno", "compartmentid", "comp", "compno", "compid", "compt", "cpt", "cptno",
           "block", "blockno", "blockid", "blok", "noblok", "petak", "nopetak", "kompartemen", "kompartmen",
           "compartimento", "compartiment", "abteilung", "vak", "particellaforestale"],
    "k": ["subcompartment", "subcompartmentno", "subcomp", "subcompno", "subcpt", "subblock", "subblok", "anakpetak",
          "subkompartemen", "subkompartmen", "subcompartimento", "souscompartiment", "unterabteilung",
          "sottoparticella"],
    "lo": ["stand", "standno", "standid", "standnumber", "lot", "lotno", "lotid", "lotnumber", "lote", "rodal",
           "talhao", "bestand", "peuplement", "popolamento", "tegakan"],
    "lot_name": ["standname", "standcode", "lotname", "lotcode", "nombrerodal", "codigorodal", "codrodal",
                 "nometalhao", "codigotalhao", "codtalhao"],
    "seq": ["seq", "seqno", "sequence", "serialno", "nourut"],
    "area": ["areaha", "areah", "hectares", "hectare", "hect", "sizeha", "aream2", "areagis", "areacalc", "gisarea",
             "calcarea", "polyarea", "luas", "luasha", "luasan", "luaslahan", "superficie", "superficieha", "sup",
             "suph", "surface", "surfaceha", "flache", "flaeche", "flacheha", "flaecheha", "oppervlakte", "oppha"],
    "area_doc": ["declaredarea", "areadeclared", "legalarea", "titlearea", "certarea", "luassertifikat",
                 "luasdokumen"],
    "year": ["plantyear", "plantingyear", "yearplanted", "yearplant", "plantedyear", "yrplanted", "yearofplanting",
             "establishmentyear", "estyear", "yearestablished", "tahuntanam", "thntanam", "tahunpenanaman",
             "anoplantio", "anodeplantio", "anoplantacion", "anodeplantacion", "anneeplantation",
             "anneedeplantation", "pflanzjahr", "begrundungsjahr", "plantjaar", "aanplantjaar", "annoimpianto",
             "annodiimpianto", "taonngpagtatanim"],
    "month": ["plantmonth", "plantingmonth", "bulantanam", "mesplantio", "mesplantacion", "moisplantation"],
    "species": ["species", "spp", "sp", "treespecies", "speciesname", "mainspecies", "plantedspecies",
                "dominantspecies", "especie", "especies", "especieplantada", "essence", "essences",
                "essenceprincipale", "baumart", "hauptbaumart", "boomsoort", "specie", "speciearborea", "jenis",
                "jenistanaman", "jenispohon", "jeniskayu", "spesies", "uringpuno"],
    "owner": ["owner", "ownername", "landowner", "landownername", "holder", "holdername", "farmer", "farmername",
              "grower", "growername", "smallholder", "propietario", "nombrepropietario", "proprietario",
              "nomeproprietario", "proprietaire", "nomproprietaire", "eigentumer", "eigentuemer", "besitzer",
              "eigenaar", "pemilik", "namapemilik", "pemiliklahan", "petani", "namapetani", "mayari"],
    "idno": ["nik", "noktp", "ktp", "nationalid", "nationalidno", "idcard", "idcardno", "nric", "mykad", "noic",
             "icno", "passport", "passportno", "dni", "cpf", "cni", "ssn", "citizenid", "personalid", "philsys"],
    "birth": ["birthyear", "yearofbirth", "yob", "dob", "birthdate", "dateofbirth", "fechanacimiento",
              "fechadenacimiento", "datanascimento", "datadenascimento", "datenaissance", "datedenaissance",
              "geburtsdatum", "geburtsjahr", "geboortedatum", "geboortejaar", "datanascita", "tanggallahir",
              "tgllahir", "tahunlahir", "thnlahir"],
    "village": ["village", "villagename", "dusun", "kampung", "kampong", "muban", "phum", "sitio", "purok", "aldea",
                "vereda", "povoado", "hameau", "dorf", "dorp", "frazione"],
    "commune": ["commune", "communename", "barangay", "brgy", "tambon", "khum", "sangkat", "mukim", "kelurahan",
                "desa", "namadesa", "subdistrict", "municipality", "municipio", "municipalidad", "comune",
                "gemeinde", "gemeente"],
    "district": ["district", "districtname", "kecamatan", "amphoe", "amphur", "srok", "khan", "daerah", "distrito",
                 "county", "kreis", "landkreis", "kabupaten", "regency"],
    "province": ["province", "provincename", "provinsi", "propinsi", "changwat", "khet", "khoueng", "negeri",
                 "provincia", "provinz", "provincie", "departamento", "departement", "kanton", "canton"],
    "sheet": ["sheet", "sheetno", "mapsheet", "mapsheetno", "hoja", "folha", "feuille", "blatt", "kaartblad",
              "foglio", "lembar", "nolembar"],
    "parcel": ["parcel", "parcelno", "parcelid", "parcelnumber", "landparcel", "parcela", "parcelle", "flurstuck",
               "flurstueck", "perceel", "perceelnummer", "particellacatastale", "persil", "nopersil", "nib",
               "nobidang", "cadastralno"],
    "landuse": ["landuse", "landusecode", "lulc", "landcover", "covertype", "foresttype", "standtype", "vegtype",
                "usosuelo", "usodelsuelo", "coberturasuelo", "usosolo", "usodosolo", "occupationsol", "occsol",
                "nutzung", "landnutzung", "bodenbedeckung", "landgebruik", "bodemgebruik", "usosuolo",
                "penggunaanlahan", "tutupanlahan", "gunatanah"],
    "plot": ["sampleplot", "sampleplotid", "sampleplotno"],
    "d13": ["dbh", "dbhcm", "dbhmm", "diameter", "diam", "dap", "dapcm", "dhp", "bhd", "diametro", "diametre",
            "durchmesser"],
    "hvn": ["treeheight", "totalheight", "heighttotal", "htot", "ht", "hdom", "alturatotal", "alturaarbol",
            "hauteurtotale", "baumhoehe", "baumhohe", "boomhoogte", "altezzatotale", "tinggipohon", "tinggitotal"],
    "name": ["nombre", "nome", "nom", "naam", "nama", "pangalan"],
    "road_class": ["roadtype", "roadclass", "kelasjalan", "jenisjalan", "tipovia", "tipodevia", "classeroute",
                   "strassenklasse", "wegtype", "tipostrada"],
    "water_class": ["watertype", "riverclass", "streamorder", "strahler", "jenissungai", "tiporio"],
    "status": ["status", "statut", "zustand"],
    "age_class": ["ageclass", "agegroup", "claseedad", "classeidade", "classedage", "altersklasse",
                  "leeftijdsklasse", "kelasumur", "kumpulanumur"],
    "age": ["age", "standage", "treeage", "edad", "idade", "alter", "leeftijd", "umur", "umurtegakan"],
    "origin": ["origin", "standorigin", "origen", "origem", "origine"],
    "canopy": ["canopy", "canopycover", "canopyclosure", "crowncover", "crownclosure", "coberturacopa", "couvert",
               "kronenschluss", "tutupantajuk"],
    "purpose": ["forestfunction", "fungsihutan", "fungsikawasan", "managementclass"],
    "volume": ["volume", "vol", "volm3", "volumem3", "standvolume", "growingstock", "volumen", "vorrat"],
    "owner_code": ["ownerid", "ownercode", "ownerno", "farmerid", "farmercode", "growerid"],
    "owner_type": ["ownertype", "ownership", "ownershiptype", "tipopropietario", "tipoproprietario", "jenispemilik"],
    "place": ["place", "placename", "location", "locality", "lokasi", "localidad", "lieu"],
    "old_lot": ["oldlot", "oldstand", "previousstand", "prevstand"],
    "x": ["northing", "north", "utmn", "utmy", "norte", "ycoordnorth"],
    "y": ["easting", "east", "utme", "utmx", "este"],
    "lon": ["longitud", "longitudine", "bujur", "longdd", "londd"],
    "lat": ["latitud", "latitudine", "lintang", "latdd"],
    "elev": ["alt", "altitude", "altitud", "altitudine", "ketinggian", "elevasi", "hoehe", "hohe", "hoogte", "quota",
             "cota"],
    "date": ["fecha", "datum", "tanggal", "tgl", "petsa", "surveydate"],
    "dispute": ["dispute", "sengketa"],
    "tenure": ["tenure", "landtenure", "statuslahan", "tenencia"],
    "contract": ["contract", "kontrak", "contrato"],
}


def _merge_intl() -> None:
    """Nối tên nước ngoài vào sau tên Việt Nam; tên đã thuộc vai trò khác thì bỏ (mỗi tên chỉ một vai trò)."""
    seen = {p for pats in ROLES.values() for p in pats}
    for role, names in INTL.items():
        lst = ROLES.setdefault(role, [])
        for n in names:
            if n not in seen:
                lst.append(n)
                seen.add(n)


_merge_intl()
# Philippines: barangay là cấp xã, municipality / city là cấp huyện — khi đã có barangay thì municipality là huyện
ROLES["district"] += ["municipality", "municipio", "municipalidad", "city", "citymunicipality"]
ROLES["species"] += ["clone", "clon", "klon"]          # rừng trồng dòng vô tính (bạch đàn, keo): dòng = giống trồng

_NO = r"(no|nr|num|number|id|code|nummer|numero|cod|codigo)?"
FUZZY_INTL = {
    "tk": r"^(comp|compartment|compt|cpt|block|blok|petak|kompart[ae]?men|compartimento|compartiment|abteilung)"
          + _NO + r"\d*$",
    "k": r"^(sub(comp|compartment|compt|cpt|block|blok)|anakpetak|subkompart[ae]?men|subcompartimento|"
         r"souscompartiment|unterabteilung|sottoparticella)" + _NO + r"\d*$",
    "lo": r"^(stand|lot|lote|rodal|talhao|bestand|peuplement|tegakan)" + _NO + r"\d*$",
    "area": r"^(area|luas|luasan|superficie|surface|flache|flaeche|oppervlakte)(in)?(ha|hectares?|m2|sqm|gis|calc|"
            r"calculated|computed|total|measured|map|lahan|tanam|bersih|netto|net)?\d*$|^size(in)?(ha|hectares?|m2)$|"
            r"^hectares?\d*$",
    "year": r"^(plant(ing|ed)?|establish(ment|ed)?|est)(year|yr)\d*$|^(year|yr)(planted|plant|ofplanting|"
            r"ofestablishment|established|est)\d*$|^(tahun|thn)(tanam|penanaman)\d*$|^ano(de)?(plantio|plantacion)"
            r"\d*$|^annee(de)?plantation\d*$|^(pflanz|begrundungs)jahr\d*$|^(aan)?plantjaar\d*$|"
            r"^anno(di)?impianto\d*$",
    "species": r"^(tree|main|planted|crop|dominant)?(species|spp?|specie|especies?|essences?|(haupt)?baumart|"
               r"boomsoort|spesies)(name|code|planted|main|principale)?\d*$|^jenis(tanaman|pohon|kayu)?\d*$",
    "owner": r"^(land|forest)?(owner|holder|farmer|grower|proprietario|propietario|proprietaire|eigentu(e)?mer|"
             r"eigenaar|pemilik|petani)(name|nama|nombre|nome|nom)?\d*$|^(nama|nombre|nome|nom)(pemilik|petani|"
             r"propietario|proprietario|proprietaire|owner)$",
    "commune": r"^(commune|municipality|municipio|comune|gemeinde|gemeente|desa|kelurahan|barangay|brgy|tambon|"
               r"khum|sangkat|mukim)(name|nama|code|id|kode)?$",
    "district": r"^(district|kecamatan|kec|amphoe|amphur|srok|daerah|distrito|kreis|county)(name|nama|code|id|kode)?$",
    "province": r"^(province|provinsi|propinsi|prov|changwat|khet|negeri|provincia|provinz|provincie)"
                r"(name|nama|code|id|kode)?$",
    "village": r"^(village|dusun|kampung|kampong|muban|phum|aldea|dorf|dorp)(name|nama)?$",
}
for _k, _p in FUZZY_INTL.items():
    FUZZY[_k] = f"(?:{FUZZY[_k]})|(?:{_p})" if _k in FUZZY else _p

# cấu trúc trường bản đồ hiện trạng / kiểm kê rừng thường gặp (MATINH… MALDLR, MALR3, CAPTUOI, CHURUNG…)
SCHEMA_HT = {"matinh", "mahuyen", "maxa", "xa", "tk", "khoanh", "lo", "thuad", "tobando", "ddanh", "dtich", "nggocr",
             "ldlr", "maldlr", "sldlr", "namtr", "captuoi", "ktan", "nggocrt", "thanhrung", "mgo", "mtn", "mgolo",
             "mtnlo", "lapdia", "malr3", "mdsd", "mamdsd", "dtuong", "churung", "machur", "trchap", "quyensd",
             "thoihansd", "khoan", "nqh", "nguoink", "nguoitrch", "mangnk", "mangtrch", "ngsinh", "kd", "vd",
             "capkd", "capvd", "locu", "vitrithua", "tinh", "huyen"}
SCHEMAS = {"hien_trang": "cấu trúc trường bản đồ hiện trạng / kiểm kê rừng (MALDLR, MALR3, CAPTUOI, CHURUNG…)"}
FIRE_FIELDS = {"brightness", "brightti4", "brighti4", "brightti5", "brighti5", "brightt31", "frp", "brightt"}
GPS_FIELDS = {"trackfid", "tracksegid", "tracksegpointid", "routefid", "routepointid"}
EUDR_FIELDS = {"producername", "productionplace", "producercountry", "productionplaceid"}
WDPA_FIELDS = {"wdpaid", "wdpapid", "iucncat", "desig", "desigeng", "desigtype", "statusyr", "govtype"}

PERSONAL_KINDS = {
    "ten": ("Họ tên", ["churung", "tenchurung", "chuho", "tenchu", "hoten", "chusudung", "chusd", "tenchusudung",
                       "chudat", "tenchuho", "hotenchuho", "nguoidaidien", "daidien", "tennguoi", "nguoinhan",
                       "nguoink", "nguoinhankhoan", "nguoitrch", "nguoitranhchap"]),
    "vochong": ("Vợ / chồng", ["chong", "vo", "hotenchong", "hotenvo", "tenvo", "tenchong", "vochong"]),
    "namsinh": ("Năm / ngày sinh", ["namsinh", "ngaysinh", "namsinhchu", "ns", "namsinhchong", "namsinhvo",
                                    "ngsinh"]),
    "cccd": ("Số CCCD / CMND", ["cccd", "socccd", "cmnd", "socmnd", "cmt", "cancuoc", "socancuoc", "sodinhdanh",
                                "madinhdanh", "cccdchong", "cccdvo"]),
    "ngaycap": ("Ngày / nơi cấp giấy tờ", ["ngaycapcccd", "ngaycapcmnd", "ngaycap", "noicap", "noicapcccd",
                                           "ngaycapcancuoc"]),
    "sdt": ("Số điện thoại", ["sdt", "dienthoai", "sodienthoai", "phone", "mobile", "didong", "sodt"]),
    "email": ("Email", ["email", "mail", "thudientu"]),
    "diachi": ("Địa chỉ", ["diachi", "noio", "thuongtru", "hokhau", "diachithuongtru", "choohientai"]),
    "gcn": ("Mã / ngày cấp giấy chứng nhận", ["mabiado", "sobiado", "magcn", "sogcn", "seri", "sophathanh", "sovaoso",
                                              "ngaycapbiado", "ngaycapgcn", "sogiaychungnhan", "sogcnqsdd",
                                              "ngaycapso"]),
    "thua": ("Tờ / thửa (liên kết GCN)", ["tobando", "thuadat", "sothua", "soto", "sotobando", "sothuadat"]),
}
# tên trường cá nhân của các nước khác (nối sau tên Việt Nam)
PERSONAL_INTL = {
    "ten": ["owner", "ownername", "landowner", "landownername", "farmer", "farmername", "grower", "growername",
            "holdername", "smallholder", "propietario", "nombrepropietario", "proprietario", "nomeproprietario",
            "proprietaire", "nomproprietaire", "eigentumer", "eigentuemer", "eigenaar", "pemilik", "namapemilik",
            "petani", "namapetani", "mayari", "fullname", "personname", "contactname", "contactperson", "respondent",
            "namalengkap", "nombrecompleto", "nomecompleto", "nomcomplet"],
    "vochong": ["spouse", "spousename", "husband", "wife", "suami", "istri", "isteri", "conyuge", "conjuge", "epoux",
                "epouse", "ehepartner", "echtgenoot", "coniuge", "asawa"],
    "namsinh": ["birthyear", "yearofbirth", "yob", "dob", "birthdate", "dateofbirth", "fechanacimiento",
                "fechadenacimiento", "datanascimento", "datadenascimento", "datenaissance", "datedenaissance",
                "geburtsdatum", "geburtsjahr", "geboortedatum", "geboortejaar", "datanascita", "tanggallahir",
                "tgllahir", "tahunlahir", "thnlahir", "ttl", "tempattanggallahir", "kapanganakan"],
    "cccd": ["nik", "noktp", "ktp", "nationalid", "nationalidno", "idcard", "idcardno", "nric", "mykad", "noic",
             "icno", "passport", "passportno", "dni", "nie", "cpf", "cni", "ssn", "citizenid", "personalid",
             "philsys", "taxid", "npwp", "nif", "bsn", "codicefiscale"],
    "ngaycap": ["issuedate", "dateofissue", "issueplace", "placeofissue", "fechaexpedicion", "dataemissao"],
    "sdt": ["phone", "phoneno", "phonenumber", "tel", "telno", "telp", "telephone", "telefono", "telefone", "telepon",
            "notelp", "notelepon", "nohp", "handphone", "mobile", "mobileno", "cell", "cellphone", "celular",
            "whatsapp", "telefon", "telefoon", "telefonnummer", "telefoonnummer", "contactno", "contactnumber"],
    "email": ["emailaddress", "correo", "correoelectronico", "courriel", "surel"],
    "diachi": ["address", "addr", "homeaddress", "alamat", "direccion", "domicilio", "endereco", "morada", "adresse",
               "anschrift", "adres", "indirizzo", "tirahan"],
    "gcn": ["certificateno", "titleno", "titlenumber", "landtitle", "deedno", "sertifikat", "nosertifikat",
            "nomorsertifikat", "shm"],
    "thua": ["parcel", "parcelno", "parcelid", "persil", "nopersil", "nib", "flurstuck", "flurstueck", "perceel",
             "perceelnummer"],
}
for _k, _names in PERSONAL_INTL.items():
    _lab, _pats = PERSONAL_KINDS[_k]
    _pats.extend(n for n in _names if n not in _pats)
# mức nhạy: 3 = không bao giờ in/xuất ra ngoài nếu chưa che; 2 = che khi chia sẻ; 1 = bỏ khi ẩn danh
SENSITIVITY = {"cccd": 3, "sdt": 3, "email": 3, "ngaycap": 3, "ten": 2, "vochong": 2, "namsinh": 2, "diachi": 2,
               "gcn": 2, "thua": 1}

_ID_RE = re.compile(r"^\s*(\d{9}|\d{12})\s*$")
_NUM_ID_RE = re.compile(r"^\d{9,12}$")
_PHONE_RE = re.compile(r"^\s*(\+?84|0)[\s.]?\d{2,3}([\s.]?\d{3}){2}\d?\s*$")
# số giấy tờ các nước: 13 chữ số (Thái Lan), 16 chữ số (NIK Indonesia), MyKad Malaysia 900101-14-5678
_INTL_ID_RE = re.compile(r"^\s*(\d{13}|\d{16}|\d{6}-\d{2}-\d{4})\s*$")
# số điện thoại các nước: có mã nước “+…” (8–15 chữ số) hoặc số trong nước bắt đầu bằng 0 (9–12 chữ số)
_INTL_PHONE_RE = re.compile(r"^\s*(\+\d[\d\s().\-]{7,19}|0\d[\d\s.\-]{7,14})\s*$")
_TIME_NAME_RE = re.compile(r"(time|date|ngay|created|modified|edit|update|timestamp|epoch|stamp|^ts|ts$|ms$)")
_DATE_RE = re.compile(r"^\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\s*$")

TD_RESULT_FIELDS = {"fidgoc", "tenlo", "trangthai", "trangthaima", "tiendopct", "sodot", "thangbatdau",
                    "thangketthuc", "namkt", "dientichktha", "thangxanhlai", "cansoat", "canrasoat"}
TRICHLUC_FIELDS = {"vungkey", "lokhoa", "solo", "sodinh", "sohieu", "thutu", "stt", "dthinhm2"}


def norm(name: str) -> str:
    """'Năm_Trồng ' → 'namtrong' (bỏ dấu, đ → d, chữ thường, bỏ mọi ký tự không phải chữ/số)."""
    s = unicodedata.normalize("NFD", str(name or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def roles(field_names: list) -> dict:
    """{vai trò: tên trường} — mỗi trường một vai trò, khớp chính xác tên chuẩn hóa theo thứ tự ưu tiên."""
    by = {}
    for n in field_names:
        by.setdefault(norm(n), n)
    out, used = {}, set()
    for role, pats in ROLES.items():
        for p in pats:
            n = by.get(p)
            if n and n not in used:
                out[role] = n
                used.add(n)
                break
    return out


def roles_full(field_names: list) -> tuple[dict, dict]:
    """(vai trò → trường, vai trò → cách nhận) — tên chính xác như roles(), thêm khớp gần đúng (FUZZY) cho vai trò
    chưa có, chỉ với trường chưa dùng."""
    r = roles(field_names)
    how = {k: "tên" for k in r}
    used = set(r.values())
    for role, pat in FUZZY.items():
        if role in r:
            continue
        rx = re.compile(pat)
        for n in field_names:
            if n in used:
                continue
            if rx.match(norm(n)):
                r[role] = n
                how[role] = "tên gần đúng"
                used.add(n)
                break
    return r, how


def schema_of(field_names: list) -> str:
    """Khóa cấu trúc trường quen thuộc ('hien_trang') hoặc ''."""
    nset = {norm(n) for n in field_names}
    if len(nset & SCHEMA_HT) >= 10:
        return "hien_trang"
    return ""


def role_candidates(field_names: list) -> dict:
    """{vai trò: [mọi trường khớp, theo thứ tự ưu tiên của mẫu tên]} — để chọn trường theo tỷ lệ có dữ liệu.
    Một trường có thể là ứng viên của nhiều vai trò; tên chuẩn hóa trùng nhau thì giữ trường đầu."""
    by = {}
    for n in field_names:
        by.setdefault(norm(n), n)
    out = {}
    for role, pats in ROLES.items():
        lst = [by[p] for p in pats if p in by]
        if lst:
            out[role] = list(dict.fromkeys(lst))
    return out


def personal_fields(field_names: list, samples: dict | None = None) -> dict:
    """{tên trường: loại cá nhân}. samples {tên: [giá trị mẫu]} → nhận thêm cột chứa CCCD / SĐT dù tên không gợi ý."""
    out = {}
    for n in field_names:
        k = norm(n)
        for kind, (_lab, pats) in PERSONAL_KINDS.items():
            if k in pats:
                out[n] = kind
                break
        else:
            # tên ghép: "Ten_Chu_Rung_Moi", "CCCD_ChuHo", "SDT_lien_he", "NIK_Pemilik", "Owner_Phone"…
            if re.search(r"(cccd|cmnd|cancuoc|dinhdanh|ktp|nationalid|idcard|passport|mykad|nric|philsys)", k) or \
                    re.match(r"^(no|nomor)?(nik|dni|cpf|ssn|nie)(no|number|nr)?\d*$", k):
                out[n] = "cccd"
            elif re.search(r"(dienthoai|^sdt|sdt$|mobile|phone|telefon|telefoon|telepon|telephone|handphone|whatsapp|"
                           r"celular|^nohp|^telp|^tel$|^telno|contactno|contactnumber)", k):
                out[n] = "sdt"
            elif re.search(r"(hoten|churung|chuho|tenchu|ownername|landowner|farmername|growername|holdername|"
                           r"namapemilik|pemilik|propietario|proprietario|proprietaire|eigentu|eigenaar|fullname|"
                           r"namalengkap|contactperson|contactname)", k):
                out[n] = "ten"
            elif re.search(r"(email|correo|courriel|^surel)", k):
                out[n] = "email"
            elif re.search(r"(namsinh|ngaysinh|birth|lahir|nacimiento|nascimento|naissance|geburt|geboorte|nascita)", k):
                out[n] = "namsinh"
            elif re.search(r"(diachi|address|alamat|direccion|endereco|adresse|anschrift|indirizzo)", k):
                out[n] = "diachi"
    if samples:
        for n, vals in samples.items():
            if n in out:
                continue
            v, nums = [], 0
            for x in vals:
                if x is None or isinstance(x, bool):
                    continue
                if isinstance(x, float) and x == x and x.is_integer():
                    x = int(x)
                if isinstance(x, int):
                    nums += 1
                t = str(x).strip()
                if t and t not in ("NULL", "0"):
                    v.append(t)
            if len(v) < 3:
                continue
            idre = _NUM_ID_RE if nums >= 0.6 * len(v) else _ID_RE  # cột số: CCCD mất số 0 đầu → 9–12 chữ số
            timeish = bool(_TIME_NAME_RE.search(norm(n)))       # mốc thời gian tính bằng mili giây cũng 13 chữ số
            ids = sum(1 for x in v if idre.match(x) or (not timeish and _INTL_ID_RE.match(x)))
            ph = sum(1 for x in v if _PHONE_RE.match(x) or (not timeish and _INTL_PHONE_RE.match(x)))
            if ids >= 0.6 * len(v):
                out[n] = "cccd"
            elif ph >= 0.6 * len(v):
                out[n] = "sdt"
    return out


def fingerprint(field_names: list) -> str:
    """Dấu vân tay cấu trúc (12 ký tự hex) — chỉ theo tập tên trường chuẩn hóa, không theo thứ tự, kiểu hay dữ liệu
    (cùng mẫu bảng xuất ra Shapefile hay GeoJSON vẫn cùng dấu)."""
    s = "|".join(sorted({norm(n) for n in field_names if norm(n) not in ("fid", "ogcfid", "id", "objectid")}))
    return hashlib.sha1(s.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def detect_type(field_names: list, geom: str, n_features: int | None = None) -> tuple[str, float, dict, list]:
    """(loại, độ tin cậy 0–1, vai trò, [lý do]). geom: 'polygon' | 'line' | 'point' | 'none'."""
    t, conf, r, why = _detect_type(field_names, geom, n_features)
    return t, conf, fit_roles(t, geom, r), why


GENERIC_SPECIES = ("loai", "jenis")  # tên trường chung chung: “loại” — chỉ là loài cây trên lớp lô / ô tiêu chuẩn


def fit_roles(kind: str, geom: str, r: dict) -> dict:
    """Trường chung chung “loai” chỉ là loài cây trên lớp vùng (lô, thửa) và ô tiêu chuẩn; trên lớp đường giao thông là
    cấp / loại đường, lớp sông suối là loại sông suối; lớp đường, điểm khác: không coi là loài cây."""
    f = r.get("species")
    if f is None or norm(f) not in GENERIC_SPECIES or geom == "polygon" or kind in ("lo_rung", "otc", "thua_dat"):
        return r
    r = dict(r)
    r.pop("species", None)
    if kind == "giao_thong" and "road_class" not in r:
        r["road_class"] = f
    elif kind == "thuy_he" and "water_class" not in r:
        r["water_class"] = f
    return r


def _detect_type(field_names: list, geom: str, n_features: int | None = None) -> tuple[str, float, dict, list]:
    r, _how = roles_full(field_names)
    nset = {norm(n) for n in field_names}
    why: list = []
    if nset & TD_RESULT_FIELDS and len(nset & TD_RESULT_FIELDS) >= 4:
        return "td_ketqua", 0.95, r, ["có các trường kết quả rà soát của plugin (" +
                                      ", ".join(sorted(nset & TD_RESULT_FIELDS)[:4]) + "…)"]
    if len(nset & TRICHLUC_FIELDS) >= 3:
        return "trich_luc", 0.9, r, ["có các trường của Trích lục (" + ", ".join(sorted(nset & TRICHLUC_FIELDS)[:4])
                                     + "…)"]
    # các loại dữ liệu nhận bằng bộ trường đặc trưng
    if len(nset & EUDR_FIELDS) >= 2:
        return "eudr", 0.9, r, ["có trường khai báo EUDR (" + ", ".join(sorted(nset & EUDR_FIELDS)) + ")"]
    if nset & FIRE_FIELDS and (nset & {"acqdate", "confidence", "acqtime", "satellite"}) and geom in ("point", "none"):
        return "diem_chay", 0.9, r, ["có trường điểm nóng vệ tinh (" + ", ".join(sorted(nset & FIRE_FIELDS)) + ")"]
    if nset & GPS_FIELDS or ({"ele", "time"} <= nset and nset & {"sym", "name", "cmt", "desc"}):
        return "gps", 0.85, r, ["có trường của tệp GPS (ele, time, track…)"]
    if len(nset & WDPA_FIELDS) >= 2:
        return "bao_ton", 0.85, r, ["có trường khu bảo tồn (WDPA: " + ", ".join(sorted(nset & WDPA_FIELDS)) + ")"]
    if geom == "none":
        if ("x" in r and "y" in r) or ("lon" in r and "lat" in r):
            return "toa_do", 0.8, r, ["bảng chưa có hình, có cột tọa độ (" + ", ".join(
                r[k] for k in ("x", "y", "lon", "lat") if k in r) + ")"]
        return "khac", 0.2, r, ["bảng không có hình"]
    if geom == "polygon" and schema_of(field_names) == "hien_trang":
        return "lo_rung", 0.97, r, [SCHEMAS["hien_trang"]]
    if geom == "line":
        osm_road = "fclass" in nset and bool(nset & {"oneway", "maxspeed", "bridge", "tunnel", "ref"})
        osm_water = "fclass" in nset and "width" in nset and not osm_road
        if "road_class" in r or osm_road or any(re.search(r"(duong|road|highway|giaothong|street|jalan|calle|"
                                                          r"carretera|estrada|rodovia|strasse|strada|thanon|"
                                                          r"^weg|weg$)", x) for x in nset):
            return "giao_thong", 0.7, r, ["lớp đường, có trường cấp / loại đường"]
        if "water_class" in r or osm_water or any(re.search(r"(song|suoi|kenh|waterway|thuy|river|stream|canal|"
                                                            r"sungai|creek|riviere|fleuve|fluss|rivier|fiume|"
                                                            r"torrente|khlong|watercourse|waterloop|^rio|rio$|"
                                                            r"^kali)", x) for x in nset):
            return "thuy_he", 0.7, r, ["lớp đường, có trường sông / suối"]
        if "elev" in r:
            return "duong_dong_muc", 0.75, r, [f"lớp đường, có trường độ cao ({r['elev']})"]
        return "khac", 0.3, r, ["lớp đường"]
    if geom == "point":
        if "plot" in r or ("d13" in r and "hvn" in r):
            return "otc", 0.85, r, ["có trường số hiệu ô tiêu chuẩn / D1.3, Hvn"]
        if ("x" in r and "y" in r) or ("lon" in r and "lat" in r):
            return "toa_do", 0.6, r, ["lớp điểm có cột tọa độ (" + ", ".join(
                r[k] for k in ("x", "y", "lon", "lat") if k in r) + ")"]
        return "diem", 0.5, r, ["lớp điểm"]
    lotish = "lo" in r or "lot_name" in r  # mã lô dạng “Ma_Lo_Rung” cũng tính như trường lô
    score_lo = sum(k in r for k in ("tk", "k")) * 0.25 + (0.25 if lotish else 0) + \
        sum(k in r for k in ("year", "species", "owner")) * 0.1
    score_thua = sum(k in r for k in ("sheet", "parcel")) * 0.35 + ("landuse" in r) * 0.1
    if "plot" in r or ("d13" in r and "hvn" in r):
        return "otc", 0.85, r, ["có trường số hiệu ô tiêu chuẩn / D1.3, Hvn"]
    if score_lo >= 0.5:
        why.append("có trường " + ", ".join(r[k] for k in ("tk", "k", "lo", "lot_name", "year", "species", "owner")
                                             if k in r))
        return "lo_rung", min(0.99, 0.5 + score_lo / 2), r, why
    if score_thua >= 0.7:
        why.append("có trường tờ bản đồ / số thửa (" + ", ".join(r[k] for k in ("sheet", "parcel") if k in r) + ")")
        return "thua_dat", 0.85, r, why
    if "purpose" in r and score_lo < 0.5 and "parcel" not in r:
        return "quy_hoach", 0.7, r, [f"có trường loại rừng theo mục đích ({r['purpose']}), không có tiểu khu / lô"]
    if ("commune" in r or "province" in r or "district" in r) and ("tk" not in r and not lotish) and \
            not (set(r) & {"year", "species", "owner"}) and (n_features is None or n_features <= 5000) and \
            len(nset) <= 15:
        return "hanh_chinh", 0.7, r, ["có trường xã / huyện / tỉnh, ít trường khác"]
    if score_lo >= 0.25 and ("year" in r or "species" in r):
        return "lo_rung", 0.6, r, ["có trường năm trồng / loài cây"]
    if geom == "polygon" and "year" in r and "species" in r:
        return "lo_rung", 0.55, r, ["có trường năm trồng và loài cây"]
    if geom == "polygon":
        return "khac", 0.3, r, ["lớp vùng"]
    return "khac", 0.2, r, []


def geom_kind_name(geometry_type: int) -> str:
    """QgsWkbTypes.GeometryType / Qgis.GeometryType (0 điểm, 1 đường, 2 vùng, 3 không rõ, 4 không hình)."""
    return {0: "point", 1: "line", 2: "polygon"}.get(int(geometry_type), "none")


def layer_geom_kind(layer) -> str:
    try:
        gt = layer.geometryType()
        return geom_kind_name(int(gt.value) if hasattr(gt, "value") else int(gt))
    except Exception as _td_e:  # noqa: BLE001
        _log_note("core.fingerprint:layer_geom_kind", _td_e)
        return "none"


def layer_samples(layer, names: list | None = None, limit: int = 300) -> dict:
    """{tên trường: [giá trị]} từ tối đa `limit` đối tượng đầu (không hình học) — để nhận trường cá nhân theo giá trị."""
    from qgis.core import QgsFeatureRequest

    flds = layer.fields()
    idx = [flds.indexOf(n) for n in (names or flds.names())]
    idx = [i for i in idx if i >= 0]
    req = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(idx).setLimit(limit)
    out = {flds.at(i).name(): [] for i in idx}
    for f in layer.getFeatures(req):
        for i in idx:
            out[flds.at(i).name()].append(f.attribute(i))
    return out


def layer_profile(layer) -> dict:
    """Tóm tắt một lớp vector: loại, vai trò, trường cá nhân, dấu vân tay."""
    names = layer.fields().names()
    gk = layer_geom_kind(layer)
    t, conf, r, why = detect_type(names, gk, layer.featureCount())
    cand = [f.name() for f in layer.fields() if not f.typeName().lower().startswith(("date", "bool", "time"))]
    samples = layer_samples(layer, cand[:80])
    return {"type": t, "type_name": TYPES[t], "confidence": conf, "roles": r, "why": why, "geom": gk,
            "personal": personal_fields(names, samples), "fingerprint": fingerprint(names)}
