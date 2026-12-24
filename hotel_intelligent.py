"""
APPLICATION DE RECOMMANDATION INTELLIGENTE D'HOTELS
Technologies : Python / Tkinter / MySQL / Amadeus API / OpenAI API (facultatif)

Installation dans le terminal VS Code :
    py -m pip install mysql-connector-python requests

Configuration :
    1. Vérifier les paramètres MYSQL_* ci-dessous.
    2. Créer un compte développeur Amadeus et renseigner AMADEUS_CLIENT_ID
       et AMADEUS_CLIENT_SECRET pour rechercher de vrais hôtels et offres.
    3. (Facultatif) Renseigner OPENAI_API_KEY pour activer la compréhension
       des demandes en langage naturel.
    4. Lancer : py hotel_intelligent.py

Important :
- L'application crée automatiquement les tables nécessaires.
- Elle effectue de la recherche et de la recommandation, pas encore de réservation.
- Les tarifs/disponibilités viennent de l'API lorsqu'elle est configurée.
- Sans API Amadeus, l'application recommande les hôtels déjà enregistrés
  dans la table hotels (tu peux y ajouter tes propres données de test).
"""

import os
import json
import hashlib
import secrets
import hmac
import re
from datetime import date, timedelta
from tkinter import *
from tkinter import ttk, messagebox

import mysql.connector
import requests



# ============================================================
# 1. CONFIGURATION
# ============================================================

MYSQL_HOST = "localhost"
MYSQL_PORT = 3306                 # Garde 5440 si c'est le port de ton MySQL
MYSQL_USER = "root"
MYSQL_PASSWORD = ""
MYSQL_DATABASE = "gestion_utilisateurs"

# Mets les clés dans les variables d'environnement Windows plutôt
# que de les publier dans ton code.
AMADEUS_CLIENT_ID = os.getenv("AMADEUS_CLIENT_ID", "")
AMADEUS_CLIENT_SECRET = os.getenv("AMADEUS_CLIENT_SECRET", "")
AMADEUS_BASE_URL = "https://test.api.amadeus.com"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-6.2-sol")

CURRENCY = "EUR"


# ============================================================
# 2. MYSQL : CONNEXION ET CREATION DES TABLES
# ============================================================

def connecter_db():
    return mysql.connector.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DATABASE,
        charset="utf8mb4"
    )


def preparer_base():
    """Crée la base et les tables nécessaires si elles n'existent pas."""
    connexion_serveur = mysql.connector.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        charset="utf8mb4"
    )
    curseur_serveur = connexion_serveur.cursor()
    curseur_serveur.execute(
        f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DATABASE}` "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )
    curseur_serveur.close()
    connexion_serveur.close()

    db = connecter_db()
    cur = db.cursor()
    # CREATION DE LA TABLE UTILISATEURS

    cur.execute("""
        CREATE TABLE IF NOT EXISTS utilisateurs (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nom VARCHAR(150) NOT NULL,
            email VARCHAR(200) NOT NULL UNIQUE,
            mot_de_passe VARCHAR(255) NOT NULL,
            date_creation TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS preferences (
            id INT AUTO_INCREMENT PRIMARY KEY,
            utilisateur_id INT NOT NULL UNIQUE,
            pays VARCHAR(100),
            ville VARCHAR(100),
            emplacement VARCHAR(100),
            budget_min DECIMAL(10,2) DEFAULT 0,
            budget_max DECIMAL(10,2) DEFAULT 0,
            confort INT DEFAULT 0,
            services TEXT,
            FOREIGN KEY (utilisateur_id)
                REFERENCES utilisateurs(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS hotels (
            id INT AUTO_INCREMENT PRIMARY KEY,
            source VARCHAR(40) DEFAULT 'LOCAL',
            source_id VARCHAR(200),
            nom VARCHAR(200) NOT NULL,
            pays VARCHAR(100),
            ville VARCHAR(100),
            adresse VARCHAR(300),
            latitude DECIMAL(10,7),
            longitude DECIMAL(10,7),
            prix DECIMAL(10,2),
            devise VARCHAR(10) DEFAULT 'EUR',
            confort INT DEFAULT 0,
            services TEXT,
            description TEXT,
            url TEXT,
            date_maj TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY unique_source_hotel (source, source_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS recherches (
            id INT AUTO_INCREMENT PRIMARY KEY,
            utilisateur_id INT NOT NULL,
            pays VARCHAR(100),
            ville VARCHAR(100),
            emplacement VARCHAR(100),
            budget_min DECIMAL(10,2),
            budget_max DECIMAL(10,2),
            confort INT,
            services TEXT,
            date_recherche TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (utilisateur_id)
                REFERENCES utilisateurs(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS recommandations (
            id INT AUTO_INCREMENT PRIMARY KEY,
            utilisateur_id INT NOT NULL,
            hotel_id INT NOT NULL,
            score DECIMAL(5,2),
            raison TEXT,
            date_recommandation TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (utilisateur_id)
                REFERENCES utilisateurs(id) ON DELETE CASCADE,
            FOREIGN KEY (hotel_id)
                REFERENCES hotels(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    db.commit()
    cur.close()
    db.close()


# ============================================================
# 3. SECURISATION DES MOTS DE PASSE
# ============================================================

def hacher_mot_de_passe(mot_de_passe):
    sel = secrets.token_bytes(16)
    empreinte = hashlib.pbkdf2_hmac(
        "sha256", mot_de_passe.encode("utf-8"), sel, 300000
    )
    return sel.hex() + ":" + empreinte.hex()


def verifier_mot_de_passe(mot_de_passe, mot_stocke):
    try:
        sel_hex, empreinte_hex = mot_stocke.split(":")
        sel = bytes.fromhex(sel_hex)
        empreinte = hashlib.pbkdf2_hmac(
            "sha256", mot_de_passe.encode("utf-8"), sel, 300000
        )
        return hmac.compare_digest(empreinte.hex(), empreinte_hex)
    except (ValueError, AttributeError):
        return False


# ============================================================
# 4. OUTILS DE BASE DE DONNEES
# ============================================================

def enregistrer_preferences(user_id, data):
    db = connecter_db()
    cur = db.cursor()
    sql = """
        INSERT INTO preferences
        (utilisateur_id, pays, ville, emplacement, budget_min,
         budget_max, confort, services)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
        pays=VALUES(pays), ville=VALUES(ville),
        emplacement=VALUES(emplacement),
        budget_min=VALUES(budget_min), budget_max=VALUES(budget_max),
        confort=VALUES(confort), services=VALUES(services)
    """
    cur.execute(sql, (
        user_id, data["pays"], data["ville"], data["emplacement"],
        data["budget_min"], data["budget_max"], data["confort"],
        data["services"]
    ))
    db.commit()
    cur.close()
    db.close()


def charger_preferences(user_id):
    db = connecter_db()
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT * FROM preferences WHERE utilisateur_id=%s", (user_id,))
    resultat = cur.fetchone()
    cur.close()
    db.close()
    return resultat


def enregistrer_recherche(user_id, data):
    db = connecter_db()
    cur = db.cursor()
    cur.execute("""
        INSERT INTO recherches
        (utilisateur_id,pays,ville,emplacement,budget_min,budget_max,
         confort,services)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
    """, (
        user_id, data["pays"], data["ville"], data["emplacement"],
        data["budget_min"], data["budget_max"], data["confort"],
        data["services"]
    ))
    db.commit()
    cur.close()
    db.close()


def charger_historique(user_id):
    db = connecter_db()
    cur = db.cursor(dictionary=True)
    cur.execute("""
        SELECT pays, ville, budget_max, confort, date_recherche
        FROM recherches
        WHERE utilisateur_id=%s
        ORDER BY date_recherche DESC LIMIT 20
    """, (user_id,))
    rows = cur.fetchall()
    cur.close()
    db.close()
    return rows


def sauvegarder_hotel(h):
    """Ajoute ou actualise un hôtel dans la base locale."""
    db = connecter_db()
    cur = db.cursor()
    source = h.get("source", "LOCAL")
    source_id = str(h.get("source_id") or h.get("nom") or secrets.token_hex(8))
    cur.execute("""
        INSERT INTO hotels
        (source,source_id,nom,pays,ville,adresse,latitude,longitude,
         prix,devise,confort,services,description,url)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
        nom=VALUES(nom), pays=VALUES(pays), ville=VALUES(ville),
        adresse=VALUES(adresse), latitude=VALUES(latitude),
        longitude=VALUES(longitude), prix=VALUES(prix),
        devise=VALUES(devise), confort=VALUES(confort),
        services=VALUES(services), description=VALUES(description),
        url=VALUES(url)
    """, (
        source, source_id, h.get("nom", "Hôtel sans nom"),
        h.get("pays", ""), h.get("ville", ""), h.get("adresse", ""),
        h.get("latitude"), h.get("longitude"), h.get("prix"),
        h.get("devise", CURRENCY), h.get("confort", 0),
        h.get("services", ""), h.get("description", ""), h.get("url", "")
    ))
    db.commit()
    cur.execute("SELECT id FROM hotels WHERE source=%s AND source_id=%s",
                (source, source_id))
    hotel_id = cur.fetchone()[0]
    cur.close()
    db.close()
    return hotel_id


def remplir_base_hotels():
    """Ajoute des hôtels fictifs de démonstration si la table est vide.

    Ces données servent à tester la recherche locale sans clé Amadeus.
    Elles ne représentent pas des hôtels/offres commerciales vérifiés.
    """
    db = connecter_db()
    cur = db.cursor()
    cur.execute("SELECT COUNT(*) FROM hotels")
    nombre = cur.fetchone()[0]
    cur.close()
    db.close()

    # Les identifiants fixes évitent les doublons : les hôtels de test sont
    # ajoutés même si la table contient déjà d'autres hôtels.
    hotels_demo = [
        {
            "source": "DEMO", "source_id": "DEMO-BISKRA-01",
            "nom": "Hôtel Démo Oasis", "pays": "Algérie", "ville": "Biskra",
            "adresse": "Centre-ville de Biskra", "prix": 55, "devise": "EUR",
            "confort": 3, "services": "Wi-Fi, Restaurant, Climatisation",
            "description": "Hôtel fictif pour tester l'application.", "url": ""
        },
        {
            "source": "DEMO", "source_id": "DEMO-BISKRA-02",
            "nom": "Résidence Démo Ziban", "pays": "Algérie", "ville": "Biskra",
            "adresse": "Zone des Ziban, Biskra", "prix": 80, "devise": "EUR",
            "confort": 4, "services": "Wi-Fi, Piscine, Restaurant, Parking",
            "description": "Hôtel fictif pour tester l'application.", "url": ""
        },
        {
            "source": "DEMO", "source_id": "DEMO-ALGER-01",
            "nom": "Hôtel Démo Casbah", "pays": "Algérie", "ville": "Alger",
            "adresse": "Centre-ville d'Alger", "prix": 95, "devise": "EUR",
            "confort": 4, "services": "Wi-Fi, Restaurant, Parking",
            "description": "Hôtel fictif pour tester l'application.", "url": ""
        },
        {
            "source": "DEMO", "source_id": "DEMO-ORAN-01",
            "nom": "Hôtel Démo Bahia", "pays": "Algérie", "ville": "Oran",
            "adresse": "Centre-ville d'Oran", "prix": 65, "devise": "EUR",
            "confort": 3, "services": "Wi-Fi, Piscine, Climatisation",
            "description": "Hôtel fictif pour tester l'application.", "url": ""
        },
        {
            "source": "DEMO", "source_id": "DEMO-CONSTANTINE-01",
            "nom": "Hôtel Démo Ponts", "pays": "Algérie", "ville": "Constantine",
            "adresse": "Centre-ville de Constantine", "prix": 70, "devise": "EUR",
            "confort": 3, "services": "Wi-Fi, Restaurant",
            "description": "Hôtel fictif pour tester l'application.", "url": ""
        }
    ]

    for hotel in hotels_demo:
        sauvegarder_hotel(hotel)


# ============================================================
# 5. GEOCODAGE : NOM DE VILLE -> COORDONNEES
# ============================================================

def obtenir_coordonnees(ville, pays):
    """Utilise Nominatim/OpenStreetMap pour localiser la ville."""
    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "city": ville,
        "country": pays,
        "format": "json",
        "limit": 1
    }
    response = requests.get(
        url, params=params,
        headers={"User-Agent": "HotelRecommendationStudentApp/1.0"},
        timeout=20
    )
    response.raise_for_status()
    resultat = response.json()
    if not resultat:
        raise ValueError("Ville introuvable. Vérifie le nom de la ville et du pays.")
    return float(resultat[0]["lat"]), float(resultat[0]["lon"])


# ============================================================
# 6. API AMADEUS : RECHERCHE D'HOTELS ET OFFRES
# ============================================================

def obtenir_token_amadeus():
    if not AMADEUS_CLIENT_ID or not AMADEUS_CLIENT_SECRET:
        raise RuntimeError(
            "Clés Amadeus absentes. Configure AMADEUS_CLIENT_ID et "
            "AMADEUS_CLIENT_SECRET dans les variables d'environnement."
        )

    response = requests.post(
        AMADEUS_BASE_URL + "/v1/security/oauth2/token",
        data={
            "grant_type": "client_credentials",
            "client_id": AMADEUS_CLIENT_ID,
            "client_secret": AMADEUS_CLIENT_SECRET
        },
        timeout=25
    )
    response.raise_for_status()
    return response.json()["access_token"]


def rechercher_hotels_amadeus(data):
    """
    1) Localise la ville.
    2) Récupère les identifiants d'hôtels autour de cette ville.
    3) Demande les offres/prix disponibles pour les dates indiquées.
    """
    token = obtenir_token_amadeus()
    headers = {"Authorization": "Bearer " + token}

    lat, lon = obtenir_coordonnees(data["ville"], data["pays"])

    url_liste = AMADEUS_BASE_URL + "/v1/reference-data/locations/hotels/by-geocode"
    r = requests.get(
        url_liste,
        headers=headers,
        params={
            "latitude": lat,
            "longitude": lon,
            "radius": 5,
            "radiusUnit": "KM",
            "hotelSource": "ALL"
        },
        timeout=30
    )
    r.raise_for_status()
    hotels = r.json().get("data", [])

    if not hotels:
        return []

    # L'API accepte un nombre limité d'identifiants par requête.
    hotel_ids = [x.get("hotelId") for x in hotels[:20] if x.get("hotelId")]
    if not hotel_ids:
        return []

    check_in = data["arrivee"]
    check_out = data["depart"]

    url_offres = AMADEUS_BASE_URL + "/v3/shopping/hotel-offers"
    r = requests.get(
        url_offres,
        headers=headers,
        params={
            "hotelIds": ",".join(hotel_ids),
            "adults": data["adultes"],
            "checkInDate": check_in,
            "checkOutDate": check_out,
            "roomQuantity": 1,
            "currency": CURRENCY
        },
        timeout=45
    )
    r.raise_for_status()

    # Associe les noms/adresses de la liste aux offres.
    infos = {x.get("hotelId"): x for x in hotels}
    resultats = []

    for element in r.json().get("data", []):
        hotel = element.get("hotel", {})
        hotel_id = hotel.get("hotelId", "")
        info = infos.get(hotel_id, {})
        adresse_obj = info.get("address", {})
        adresse = adresse_obj.get("lines", [""])[0] if adresse_obj.get("lines") else ""
        pays_code = adresse_obj.get("countryCode", data["pays"])

        offres = element.get("offers", [])
        if not offres:
            continue

        offre = offres[0]
        prix_obj = offre.get("price", {})
        try:
            # Amadeus renvoie généralement le prix total du séjour.
            # On le convertit ici en prix moyen par nuit pour le comparer
            # au budget par nuit saisi par le client.
            prix_total = float(prix_obj.get("total"))
            nombre_nuits = max(
                1, (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
            )
            prix = round(prix_total / nombre_nuits, 2)
        except (TypeError, ValueError):
            prix = None

        resultats.append({
            "source": "AMADEUS",
            "source_id": hotel_id,
            "nom": hotel.get("name", info.get("name", "Hôtel")),
            "pays": pays_code,
            "ville": data["ville"],
            "adresse": adresse,
            "latitude": info.get("geoCode", {}).get("latitude"),
            "longitude": info.get("geoCode", {}).get("longitude"),
            "prix": prix,
            "devise": prix_obj.get("currency", CURRENCY),
            "confort": int(hotel.get("rating") or 0),
            "services": "",
            "description": "Offre trouvée par Amadeus. Vérifier les conditions.",
            "url": "",
            "offre_id": offre.get("id"),
            "type_chambre": offre.get("room", {}).get("typeEstimated", {}).get("category", "")
        })

    return resultats


# ============================================================
# 7. RECOMMANDATION : SCORE SELON LES CRITERES DU CLIENT
# ============================================================

def calculer_score(hotel, criteres):
    score = 0
    raisons = []

    pays_demande = (criteres.get("pays") or "").lower()
    ville_demande = (criteres.get("ville") or "").lower()
    pays_hotel = (hotel.get("pays") or "").lower()
    ville_hotel = (hotel.get("ville") or "").lower()

    # Les résultats API sont déjà géolocalisés autour de la ville recherchée.
    if ville_demande and ville_demande in ville_hotel:
        score += 25
        raisons.append("ville correspondante")
    elif ville_demande and hotel.get("source") == "AMADEUS":
        score += 20
        raisons.append("hôtel trouvé autour de la ville demandée")

    if pays_demande and pays_demande in pays_hotel:
        score += 15
        raisons.append("pays correspondant")
    elif hotel.get("source") == "AMADEUS":
        score += 10

    prix = hotel.get("prix")
    budget_max = float(criteres.get("budget_max") or 0)
    budget_min = float(criteres.get("budget_min") or 0)

    if prix is not None and budget_max > 0:
        if budget_min <= float(prix) <= budget_max:
            score += 25
            raisons.append("prix dans votre budget")
        elif float(prix) <= budget_max:
            score += 15
            raisons.append("prix inférieur au budget maximum")
        else:
            score += max(0, 10 - min(10, (float(prix) - budget_max) / max(budget_max, 1) * 10))
    elif budget_max == 0:
        score += 10

    confort_demande = int(criteres.get("confort") or 0)
    confort_hotel = int(hotel.get("confort") or 0)
    if confort_demande == 0 or confort_hotel == 0:
        score += 10
    elif confort_hotel >= confort_demande:
        score += 15
        raisons.append("niveau de confort adapté")

    services_demandes = [
        x.strip().lower()
        for x in (criteres.get("services") or "").split(",") if x.strip()
    ]
    services_hotel = (hotel.get("services") or "").lower()
    if not services_demandes:
        score += 10
    else:
        correspondances = sum(1 for s in services_demandes if s in services_hotel)
        score += 15 * correspondances / len(services_demandes)
        if correspondances:
            raisons.append("certains services souhaités sont indiqués")

    emplacement = (criteres.get("emplacement") or "").lower()
    if not emplacement:
        score += 5
    elif emplacement in (hotel.get("adresse") or "").lower():
        score += 5
        raisons.append("emplacement correspondant")

    return round(min(score, 100), 2), raisons


def classer_et_enregistrer(user_id, hotels, criteres):
    classes = []
    for h in hotels:
        hotel_id = sauvegarder_hotel(h)
        score, raisons = calculer_score(h, criteres)
        classes.append((score, raisons, h, hotel_id))

    classes.sort(key=lambda x: x[0], reverse=True)

    db = connecter_db()
    cur = db.cursor()
    for score, raisons, hotel, hotel_id in classes:
        cur.execute("""
            INSERT INTO recommandations (utilisateur_id,hotel_id,score,raison)
            VALUES (%s,%s,%s,%s)
        """, (user_id, hotel_id, score, ", ".join(raisons)))
    db.commit()
    cur.close()
    db.close()
    return classes


def rechercher_hôtels_locaux(criteres):
    """Mode de secours : recherche dans les hôtels déjà enregistrés en MySQL."""
    db = connecter_db()
    cur = db.cursor(dictionary=True)
    cur.execute("""
        SELECT * FROM hotels
        WHERE (%s='' OR LOWER(ville) LIKE LOWER(%s))
          AND (%s='' OR LOWER(pays) LIKE LOWER(%s))
    """, (
        criteres["ville"], "%" + criteres["ville"] + "%",
        criteres["pays"], "%" + criteres["pays"] + "%"
    ))
    hotels = cur.fetchall()
    cur.close()
    db.close()
    return hotels


# ============================================================
# 8. IA CONVERSATIONNELLE FACULTATIVE
# ============================================================

def extraire_criteres_avec_ia(message):
    """
    L'IA transforme une phrase libre en critères structurés.
    Si aucune clé OpenAI n'est configurée, on utilise une extraction simple.
    """
    if OPENAI_API_KEY:
        prompt = f"""
Tu es un assistant de recherche d'hôtels.
Extrais les critères de cette demande et retourne UNIQUEMENT un objet JSON
avec les clés pays, ville, emplacement, budget_min, budget_max, confort,
services. Les services doivent être une chaîne séparée par des virgules.
Si une information manque, utilise une chaîne vide ou 0.
Demande du client : {message}
"""
        response = requests.post(
            "https://api.openai.com/v1/responses",
            headers={
                "Authorization": "Bearer " + OPENAI_API_KEY,
                "Content-Type": "application/json"
            },
            json={
                "model": OPENAI_MODEL,
                "input": prompt
            },
            timeout=45
        )
        response.raise_for_status()
        contenu = response.json()
        texte = contenu.get("output_text", "")

        if not texte:
            for item in contenu.get("output", []):
                for part in item.get("content", []):
                    if part.get("type") == "output_text":
                        texte += part.get("text", "")

        match = re.search(r"\{.*\}", texte, re.S)
        if not match:
            raise ValueError("L'assistant IA n'a pas retourné de critères lisibles.")
        return json.loads(match.group(0))

    # Mode sans clé IA : extraction basique pour dépanner.
    resultat = {
        "pays": "", "ville": "", "emplacement": "",
        "budget_min": 0, "budget_max": 0, "confort": 0, "services": ""
    }
    nombres = re.findall(r"\d+(?:[.,]\d+)?", message)
    if nombres:
        resultat["budget_max"] = float(nombres[-1].replace(",", "."))
    if "wifi" in message.lower():
        resultat["services"] = "Wi-Fi"
    if "piscine" in message.lower():
        resultat["services"] += ",Piscine"
    etoiles = re.search(r"([1-5])\s*étoile", message.lower())
    if etoiles:
        resultat["confort"] = int(etoiles.group(1))
    return resultat


# ============================================================
# 9. INTERFACE TKINTER
# ============================================================

root = Tk()
root.title("HotelSmart - Recherche et recommandation intelligente")
root.geometry("1050x720")
root.minsize(900, 650)
root.configure(bg="#EDF2F7")

utilisateur = None
resultats_actuels = []


def vider_fenetre():
    for widget in root.winfo_children():
        widget.destroy()


def champ(parent, label, variable, largeur=28):
    cadre = Frame(parent, bg="white")
    Label(cadre, text=label, bg="white", fg="#34495E",
          font=("Arial", 10, "bold")).pack(anchor="w")
    entree = Entry(cadre, textvariable=variable, width=largeur,
                   font=("Arial", 11), relief="solid", bd=1)
    entree.pack(fill="x", ipady=5, pady=(4, 10))
    cadre.pack(fill="x", padx=8, pady=3)
    return entree


def bouton(parent, texte, commande, couleur="#2471A3"):
    return Button(
        parent, text=texte, command=commande,
        bg=couleur, fg="white", activebackground=couleur,
        activeforeground="white", relief="flat",
        font=("Arial", 10, "bold"), padx=12, pady=8,
        cursor="hand2"
    )


def afficher_auth():
    vider_fenetre()
    cadre = Frame(root, bg="#EDF2F7")
    cadre.pack(expand=True)

    Label(cadre, text="HOTELSMART", bg="#EDF2F7", fg="#154360",
          font=("Arial", 27, "bold")).pack(pady=(10, 5))
    Label(cadre, text="Votre assistant intelligent de recherche d'hôtels",
          bg="#EDF2F7", fg="#566573", font=("Arial", 11)).pack(pady=(0, 20))

    notebook = ttk.Notebook(cadre)
    notebook.pack(padx=25, pady=10, ipadx=20, ipady=15)

    page_login = Frame(notebook, bg="white", padx=25, pady=20)
    page_register = Frame(notebook, bg="white", padx=25, pady=20)
    notebook.add(page_login, text="Connexion")
    notebook.add(page_register, text="Créer un compte")

    login_email = StringVar()
    login_mdp = StringVar()
    champ(page_login, "Adresse e-mail", login_email)
    champ(page_login, "Mot de passe", login_mdp)

    def connecter():
        email = login_email.get().strip()
        mdp = login_mdp.get()
        if not email or not mdp:
            messagebox.showwarning("Attention", "Remplis tous les champs.")
            return
        try:
            db = connecter_db()
            cur = db.cursor()
            cur.execute(
                "SELECT id,nom,mot_de_passe FROM utilisateurs WHERE email=%s",
                (email,)
            )
            row = cur.fetchone()
            cur.close()
            db.close()
            if row and verifier_mot_de_passe(mdp, row[2]):
                global utilisateur
                utilisateur = {"id": row[0], "nom": row[1], "email": email}
                afficher_application()
            else:
                messagebox.showerror("Connexion", "Email ou mot de passe incorrect.")
        except mysql.connector.Error as e:
            messagebox.showerror("Erreur MySQL", str(e))

    bouton(page_login, "Se connecter", connecter, "#239B56").pack(fill="x", pady=10)

    reg_nom = StringVar()
    reg_email = StringVar()
    reg_mdp = StringVar()
    champ(page_register, "Nom complet", reg_nom)
    champ(page_register, "Adresse e-mail", reg_email)
    champ(page_register, "Mot de passe (8 caractères minimum)", reg_mdp)

    def inscrire():
        nom = reg_nom.get().strip()
        email = reg_email.get().strip()
        mdp = reg_mdp.get()
        if not nom or not email or not mdp:
            messagebox.showwarning("Attention", "Remplis tous les champs.")
            return
        if "@" not in email or "." not in email.split("@")[-1]:
            messagebox.showwarning("Attention", "Adresse e-mail invalide.")
            return
        if len(mdp) < 8:
            messagebox.showwarning("Attention", "Le mot de passe doit contenir 8 caractères minimum.")
            return
        try:
            db = connecter_db()
            cur = db.cursor()
            cur.execute(
                "INSERT INTO utilisateurs (nom,email,mot_de_passe) VALUES (%s,%s,%s)",
                (nom, email, hacher_mot_de_passe(mdp))
            )
            db.commit()
            user_id = cur.lastrowid
            cur.close()
            db.close()
            global utilisateur
            utilisateur = {"id": user_id, "nom": nom, "email": email}
            messagebox.showinfo("Bienvenue", "Compte créé. Complète maintenant tes préférences.")
            afficher_application(ouvrir_preferences=True)
        except mysql.connector.IntegrityError:
            messagebox.showerror("Inscription", "Cette adresse e-mail est déjà utilisée.")
        except mysql.connector.Error as e:
            messagebox.showerror("Erreur MySQL", str(e))

    bouton(page_register, "Créer mon compte", inscrire, "#239B56").pack(fill="x", pady=10)

    Label(root, text="Les recherches réelles nécessitent une clé API Amadeus.",
          bg="#EDF2F7", fg="#7B7D7D", font=("Arial", 9)).pack(side="bottom", pady=12)


def lire_criteres_interface():
    try:
        budget_min = float(var_budget_min.get() or 0)
        budget_max = float(var_budget_max.get() or 0)
        confort = int(var_confort.get() or 0)
        adultes = int(var_adultes.get() or 1)
        if budget_min < 0 or budget_max < 0 or adultes < 1:
            raise ValueError
        if budget_max and budget_min > budget_max:
            raise ValueError
        if confort not in (0, 1, 2, 3, 4, 5):
            raise ValueError
    except ValueError:
        raise ValueError("Vérifie les budgets, le nombre d'adultes et le confort.")

    return {
        "pays": var_pays.get().strip(),
        "ville": var_ville.get().strip(),
        "emplacement": var_emplacement.get().strip(),
        "budget_min": budget_min,
        "budget_max": budget_max,
        "confort": confort,
        "services": var_services.get().strip(),
        "arrivee": var_arrivee.get().strip(),
        "depart": var_depart.get().strip(),
        "adultes": adultes
    }


def afficher_resultats(classes, message=""):
    global resultats_actuels
    resultats_actuels = classes
    for item in tableau.get_children():
        tableau.delete(item)

    for score, raisons, h, hotel_id in classes:
        prix = h.get("prix")
        prix_txt = f'{prix:.2f} {h.get("devise", CURRENCY)}' if prix is not None else "Non indiqué"
        tableau.insert("", "end", values=(
            h.get("nom", "Hôtel"),
            h.get("ville", ""),
            h.get("pays", ""),
            prix_txt,
            h.get("confort") or "NC",
            f"{score}/100"
        ))

    if message:
        messagebox.showinfo("Recherche", message)
    if not classes:
        messagebox.showinfo("Résultat", "Aucun hôtel trouvé pour ces critères.")


def lancer_recherche():
    if not var_ville.get().strip() or not var_pays.get().strip():
        messagebox.showwarning("Recherche", "Indique au minimum le pays et la ville.")
        return
    try:
        data = lire_criteres_interface()
        date.fromisoformat(data["arrivee"])
        date.fromisoformat(data["depart"])
        if data["depart"] <= data["arrivee"]:
            raise ValueError("La date de départ doit être après la date d'arrivée.")
        enregistrer_recherche(utilisateur["id"], data)

        erreur_amadeus = None
        if AMADEUS_CLIENT_ID and AMADEUS_CLIENT_SECRET:
            try:
                hotels = rechercher_hotels_amadeus(data)
                if hotels:
                    source_msg = "Résultats récupérés depuis Amadeus."
                else:
                    hotels = rechercher_hôtels_locaux(data)
                    source_msg = (
                        "Amadeus n'a retourné aucune offre pour ces critères. "
                        "Affichage des données locales disponibles."
                    )
            except requests.RequestException as erreur:
                erreur_amadeus = str(erreur)
                hotels = rechercher_hôtels_locaux(data)
                source_msg = (
                    "Connexion à Amadeus impossible. Affichage des données locales."
                )
        else:
            hotels = rechercher_hôtels_locaux(data)
            source_msg = (
                "Mode local : résultats de démonstration enregistrés dans MySQL. "
                "Configure Amadeus pour rechercher des offres réelles."
            )

        if erreur_amadeus:
            source_msg += "\nDétail API : " + erreur_amadeus[:350]

        classes = classer_et_enregistrer(utilisateur["id"], hotels, data)
        afficher_resultats(classes, source_msg)

    except requests.RequestException as e:
        messagebox.showerror("Erreur API", f"Impossible de contacter le service externe :\n{e}")
    except mysql.connector.Error as e:
        messagebox.showerror("Erreur MySQL", str(e))
    except (ValueError, KeyError, TypeError) as e:
        messagebox.showerror("Recherche", str(e))
    except Exception as e:
        messagebox.showerror("Erreur", str(e))


def enregistrer_mes_preferences():
    try:
        data = lire_criteres_interface()
        enregistrer_preferences(utilisateur["id"], data)
        messagebox.showinfo("Préférences", "Tes préférences ont été enregistrées.")
    except (ValueError, mysql.connector.Error) as e:
        messagebox.showerror("Erreur", str(e))


def charger_mes_preferences():
    p = charger_preferences(utilisateur["id"])
    if not p:
        return
    var_pays.set(p.get("pays") or "")
    var_ville.set(p.get("ville") or "")
    var_emplacement.set(p.get("emplacement") or "")
    var_budget_min.set(str(p.get("budget_min") or ""))
    var_budget_max.set(str(p.get("budget_max") or ""))
    var_confort.set(str(p.get("confort") or 0))
    var_services.set(p.get("services") or "")


def recommander_depuis_historique():
    historique = charger_historique(utilisateur["id"])
    if not historique:
        messagebox.showinfo("Historique", "Tu n'as pas encore effectué de recherche.")
        return
    derniere = historique[0]
    var_pays.set(derniere.get("pays") or "")
    var_ville.set(derniere.get("ville") or "")
    var_budget_max.set(str(derniere.get("budget_max") or ""))
    var_confort.set(str(derniere.get("confort") or 0))
    messagebox.showinfo(
        "Anciennes recherches",
        "Les critères de ta dernière recherche ont été rechargés. "
        "Clique sur « Rechercher des hôtels » pour obtenir de nouvelles propositions."
    )


def afficher_historique():
    lignes = charger_historique(utilisateur["id"])
    fen = Toplevel(root)
    fen.title("Mon historique de recherches")
    fen.geometry("650x400")
    cols = ("pays", "ville", "budget", "confort", "date")
    tv = ttk.Treeview(fen, columns=cols, show="headings")
    for c, titre in zip(cols, ("Pays", "Ville", "Budget max.", "Confort", "Date")):
        tv.heading(c, text=titre)
        tv.column(c, width=120)
    for ligne in lignes:
        tv.insert("", "end", values=(
            ligne.get("pays"), ligne.get("ville"), ligne.get("budget_max"),
            ligne.get("confort"), ligne.get("date_recherche")
        ))
    tv.pack(fill="both", expand=True, padx=10, pady=10)


def ouvrir_assistant():
    fen = Toplevel(root)
    fen.title("Assistant intelligent")
    fen.geometry("650x520")
    fen.configure(bg="white")

    Label(fen, text="Décris le séjour que tu recherches",
          bg="white", fg="#154360", font=("Arial", 16, "bold")).pack(pady=12)

    conversation = Text(fen, height=17, wrap="word", font=("Arial", 10))
    conversation.pack(fill="both", expand=True, padx=12, pady=8)
    conversation.insert("end", "Assistant : Bonjour ! Décris-moi le pays, la ville, ton budget, le confort et les services souhaités.\n\n")
    conversation.config(state="disabled")

    saisie = Entry(fen, font=("Arial", 11))
    saisie.pack(fill="x", padx=12, pady=8)

    def envoyer():
        message = saisie.get().strip()
        if not message:
            return
        saisie.delete(0, "end")
        try:
            criteres = extraire_criteres_avec_ia(message)
            for cle in ("pays", "ville", "emplacement", "services"):
                if criteres.get(cle):
                    globals()[{
                        "pays": "var_pays", "ville": "var_ville",
                        "emplacement": "var_emplacement", "services": "var_services"
                    }[cle]].set(str(criteres[cle]))
            if criteres.get("budget_min"):
                var_budget_min.set(str(criteres["budget_min"]))
            if criteres.get("budget_max"):
                var_budget_max.set(str(criteres["budget_max"]))
            if criteres.get("confort"):
                var_confort.set(str(criteres["confort"]))

            conversation.config(state="normal")
            conversation.insert("end", "Vous : " + message + "\n")
            conversation.insert(
                "end",
                "Assistant : J'ai extrait les critères que j'ai compris et je les ai placés dans le formulaire. "
                "Vérifie-les, complète les informations manquantes, puis lance la recherche.\n\n"
            )
            conversation.config(state="disabled")
            conversation.see("end")
        except Exception as e:
            messagebox.showerror("Assistant", str(e))

    bouton(fen, "Envoyer", envoyer, "#239B56").pack(pady=8)
    saisie.bind("<Return>", lambda event: envoyer())


def ouvrir_application(ouvrir_preferences=False):
    afficher_application(ouvrir_preferences)


def afficher_application(ouvrir_preferences=False):
    vider_fenetre()
    root.configure(bg="#EDF2F7")

    haut = Frame(root, bg="#154360", height=70)
    haut.pack(fill="x")
    Label(haut, text="HOTELSMART", bg="#154360", fg="white",
          font=("Arial", 19, "bold")).pack(side="left", padx=20, pady=15)
    Label(haut, text=f"Connecté : {utilisateur['nom']}",
          bg="#154360", fg="white", font=("Arial", 10)).pack(side="left", padx=20)
    bouton(haut, "Déconnexion", deconnecter, "#C0392B").pack(side="right", padx=15, pady=12)

    global var_pays, var_ville, var_emplacement
    global var_budget_min, var_budget_max, var_confort, var_services
    global var_arrivee, var_depart, var_adultes, tableau

    var_pays = StringVar()
    var_ville = StringVar()
    var_emplacement = StringVar()
    var_budget_min = StringVar(value="0")
    var_budget_max = StringVar(value="150")
    var_confort = StringVar(value="0")
    var_services = StringVar()
    var_arrivee = StringVar(value=(date.today() + timedelta(days=7)).isoformat())
    var_depart = StringVar(value=(date.today() + timedelta(days=9)).isoformat())
    var_adultes = StringVar(value="1")

    charger_mes_preferences()

    corps = Frame(root, bg="#EDF2F7")
    corps.pack(fill="both", expand=True, padx=15, pady=12)

    # Panneau de gauche réellement défilant : le Canvas garde les champs
    # dans une zone plus haute que l'écran et la Scrollbar permet d'y accéder.
    conteneur_gauche = Frame(corps, bg="white", width=350)
    conteneur_gauche.pack(side="left", fill="y", padx=(0, 12))
    conteneur_gauche.pack_propagate(False)

    canvas_gauche = Canvas(conteneur_gauche, bg="white", highlightthickness=0,
                           width=325, borderwidth=0)
    barre_gauche = Scrollbar(conteneur_gauche, orient="vertical",
                             command=canvas_gauche.yview)
    canvas_gauche.configure(yscrollcommand=barre_gauche.set)
    barre_gauche.pack(side="right", fill="y")
    canvas_gauche.pack(side="left", fill="both", expand=True)

    gauche = Frame(canvas_gauche, bg="white")
    fenetre_gauche = canvas_gauche.create_window(
        (0, 0), window=gauche, anchor="nw", width=325
    )

    def actualiser_zone_defilante(event=None):
        canvas_gauche.configure(scrollregion=canvas_gauche.bbox("all"))

    def ajuster_largeur_panneau(event):
        canvas_gauche.itemconfigure(fenetre_gauche, width=event.width)
        canvas_gauche.configure(scrollregion=canvas_gauche.bbox("all"))

    gauche.bind("<Configure>", actualiser_zone_defilante)
    canvas_gauche.bind("<Configure>", ajuster_largeur_panneau)

    # Molette Windows/macOS et boutons de défilement Linux.
    def molette_panneau(event):
        x = event.x_root
        y = event.y_root
        dedans = (canvas_gauche.winfo_rootx() <= x <= canvas_gauche.winfo_rootx() + canvas_gauche.winfo_width()
                  and canvas_gauche.winfo_rooty() <= y <= canvas_gauche.winfo_rooty() + canvas_gauche.winfo_height())
        if dedans:
            if getattr(event, "num", None) == 4:
                canvas_gauche.yview_scroll(-3, "units")
            elif getattr(event, "num", None) == 5:
                canvas_gauche.yview_scroll(3, "units")
            else:
                canvas_gauche.yview_scroll(int(-event.delta / 120) * 3, "units")

    canvas_gauche.bind_all("<MouseWheel>", molette_panneau)
    canvas_gauche.bind_all("<Button-4>", molette_panneau)
    canvas_gauche.bind_all("<Button-5>", molette_panneau)

    Label(gauche, text="Critères de recherche", bg="white", fg="#154360",
          font=("Arial", 15, "bold")).pack(pady=12)

    champ(gauche, "Pays", var_pays)
    champ(gauche, "Ville", var_ville)
    champ(gauche, "Emplacement (centre-ville, plage...)", var_emplacement)
    champ(gauche, "Budget minimum par nuit (EUR)", var_budget_min)
    champ(gauche, "Budget maximum par nuit (EUR)", var_budget_max)

    cadre_confort = Frame(gauche, bg="white")
    Label(cadre_confort, text="Confort souhaité (0 = indifférent)",
          bg="white", font=("Arial", 10, "bold")).pack(anchor="w")
    ttk.Combobox(cadre_confort, textvariable=var_confort,
                 values=["0", "1", "2", "3", "4", "5"],
                 state="readonly", width=25).pack(fill="x", pady=5)
    cadre_confort.pack(fill="x", padx=8, pady=5)

    champ(gauche, "Services (Wi-Fi, Piscine, Restaurant...)", var_services)
    champ(gauche, "Arrivée (AAAA-MM-JJ)", var_arrivee)
    champ(gauche, "Départ (AAAA-MM-JJ)", var_depart)
    champ(gauche, "Nombre d'adultes", var_adultes)

    bouton(gauche, "Enregistrer mes préférences",
           enregistrer_mes_preferences, "#239B56").pack(fill="x", padx=10, pady=5)
    bouton(gauche, "Rechercher des hôtels", lancer_recherche,
           "#2471A3").pack(fill="x", padx=10, pady=5)
    bouton(gauche, "Assistant IA", ouvrir_assistant,
           "#7D3C98").pack(fill="x", padx=10, pady=5)
    bouton(gauche, "Reprendre une ancienne recherche",
           recommander_depuis_historique, "#D68910").pack(fill="x", padx=10, pady=5)
    bouton(gauche, "Voir mon historique", afficher_historique,
           "#566573").pack(fill="x", padx=10, pady=5)

    droite = Frame(corps, bg="white")
    droite.pack(side="right", fill="both", expand=True)

    Label(droite, text="Hôtels recommandés", bg="white", fg="#154360",
          font=("Arial", 16, "bold")).pack(anchor="w", padx=15, pady=15)

    colonnes = ("nom", "ville", "pays", "prix", "confort", "score")
    tableau = ttk.Treeview(droite, columns=colonnes, show="headings")
    titres = {
        "nom": "Hôtel", "ville": "Ville", "pays": "Pays",
        "prix": "Prix/offre", "confort": "Étoiles", "score": "Score"
    }
    largeurs = {"nom": 180, "ville": 100, "pays": 90,
                "prix": 110, "confort": 65, "score": 75}
    for c in colonnes:
        tableau.heading(c, text=titres[c])
        tableau.column(c, width=largeurs[c], anchor="center")
    tableau.pack(fill="both", expand=True, padx=12, pady=8)

    Label(
        droite,
        text="Sélectionne les critères à gauche. Les scores sont des estimations de correspondance, pas des notes officielles.",
        bg="white", fg="#717D7E", wraplength=600, justify="left"
    ).pack(anchor="w", padx=15, pady=12)

    if ouvrir_preferences:
        messagebox.showinfo(
            "Bienvenue",
            "Ton compte est prêt. Complète tes préférences puis enregistre-les."
        )


def deconnecter():
    global utilisateur
    utilisateur = None
    afficher_auth()


# ============================================================
# 10. DEMARRAGE
# ============================================================

try:
    preparer_base()
    remplir_base_hotels()
    afficher_auth()
    root.mainloop()
except mysql.connector.Error as erreur:
    messagebox.showerror(
        "Connexion MySQL impossible",
        "Vérifie que MySQL est démarré et que le port, l'utilisateur et le mot de passe "
        "dans la configuration sont corrects.\n\n"
        + str(erreur)
    )
    root.destroy()
