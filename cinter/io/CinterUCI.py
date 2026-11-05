#!/usr/bin/python3

import os
import os.path
from os.path import dirname, abspath

# URLs and paths     
# pip install requests-file
import requests, time
import urllib.request
import zipfile
import json
import base64
import mimetypes
import argparse
from pathlib import Path
from typing import Dict, List, Tuple, Union, Any
from PIL import Image

#Excel
#pip install openpyxl 
from openpyxl import load_workbook
from openpyxl import Workbook
import csv
import piexif

import numpy as np
from scipy.spatial import KDTree

from cinter.imaging.cinter_gltf import CinterGLTF

from cinter.imaging.cinter_zoomify import ExportZoomify
from cinter.imaging.cinter_zoomify import caclulate_image_colors
from cinter.imaging.cinter_zoomify import caclulate_image_color
from cinter.imaging.cinter_zoomify import crop_image
from cinter.imaging.cinter_zoomify import get_colors
from cinter.imaging.cinter_zoomify import find_color
from cinter.imaging.cinter_zoomify import pub_size
from cinter.io.CinterLog import print_log

# Registry warehouse was relocated into the single sibling Builds tree.
from cinter.io.CinterIO import cinterforgeRegistryRootPath, cinterforgeRegistryInputPath
my_data_folder = str(cinterforgeRegistryRootPath()) + os.sep
my_registry_folder = str(cinterforgeRegistryInputPath())
my_prep_folder = my_data_folder + "RegistryImages"
my_sheets_output_folder = my_data_folder + "RegistryXLSX"
my_raw_images_folder = my_data_folder + "RawImages"
my_raw_data_folder = my_data_folder + "RawData"
my_database_folder = my_data_folder + "Database"
my_mosaics_folder = my_data_folder + "Mosaics"
my_uci_tiles_folder = my_data_folder + "UCITiles"


SOURCE_REGISTRY_UCI_TYPES = {"SCRY", "YGDB", "PTCG"}

class UCI:
    def __init__(self, uci_string):
        self.is_set = False
        self.is_generated_card_uci = False
        self.is_source_registry_uci = False
        self.type_code = ""
        self.date_string = ""
        self.identifier = ""
        self.publisher = ""
        self.year = 0
        self.set_code = ""
        self.number = ""
        self.language = ""
        value = str(uci_string or "").strip()
        if value.lower().endswith((".jpg", ".jpeg")):
            value = value.rsplit(".", 1)[0]
        if value:
            self._parse_v1(value)

    def _fail(self, message):
        raise ValueError(f"[CinterForgeUCI][FATAL] {message}")

    def _safe_segment(self, label, value):
        import re
        if not value or re.match(r"^[A-Za-z0-9_.-]+$", str(value)) is None:
            self._fail(f"{label} missing or unsafe: {value!r}")

    def _parse_v1(self, value):
        if "#" not in value:
            self._fail(f"UCI missing '#': {value!r}")
        parts = value.split("#")
        if len(parts) != 2:
            self._fail(f"UCI must contain exactly one '#': {value!r}")
        head, tail = parts
        if len(head) < pub_size + 5:
            self._fail(f"UCI head too short: {value!r}")
        if len(tail) < 3:
            self._fail(f"UCI tail must be cardNumber+language: {value!r}")
        publisher = head[0:pub_size]
        type_code = head[pub_size:pub_size + 4].upper()
        rest = head[pub_size + 4:]
        number = tail[:-2]
        language = tail[-2:]
        self._safe_segment("publisher", publisher)
        self._safe_segment("type code", type_code)
        self._safe_segment("card number", number)
        if len(language) != 2 or not language.isalpha():
            self._fail(f"language must be two letters: {value!r}")
        self.publisher = publisher
        self.type_code = type_code
        self.number = number
        self.language = language.lower()

        import datetime
        date_string = rest[0:8]
        identifier = rest[8:]
        looks_generated = False
        if 9 <= len(rest) <= 16 and date_string.isdigit() and identifier:
            try:
                datetime.datetime.strptime(date_string, "%Y%m%d")
                import re
                looks_generated = re.match(r"^[A-Za-z0-9_.-]{1,8}$", identifier) is not None
            except Exception:
                looks_generated = False

        # SCRY/PTCG/YGDB are valid registry source types, but they are also valid
        # local generated saved-card type codes.  Disambiguate by shape: a full
        # YYYYMMDD+identifier tail is generated; YYYY+setcode remains registry.
        if looks_generated:
            self._safe_segment("identifier", identifier)
            self._safe_segment("card number", number)
            self.is_generated_card_uci = True
            self.date_string = date_string
            self.identifier = identifier
            self.year = int(date_string[0:4])
            self.set_code = self.type_code + self.date_string + self.identifier
            self.number = number
            return

        if type_code in SOURCE_REGISTRY_UCI_TYPES:
            self._safe_segment("set code", rest)
            self.is_source_registry_uci = True
            self.set_code = rest
            self.year = 0
            return

        self._fail(f"generated UCI rest must be YYYYMMDD+identifier(1..8): {value!r}")

    def initialize_from_card(self, publisher, year_string, set_code, card_number, language):
        self._fail("legacy initialize_from_card is disabled; use initialize_from_generated_card or initialize_from_source_registry")

    def initialize_from_generated_card(self, publisher, type_code, date_string, identifier, card_number, language):
        self.__init__(f"{publisher}{type_code}{date_string}{identifier}#{card_number}{language}")

    def initialize_from_source_registry(self, publisher, source_type_code, set_code, card_number, language, year_string=""):
        self.__init__(f"{publisher}{source_type_code}{set_code}#{card_number}{language}")
        if str(year_string or "").isdigit():
            self.year = int(year_string)

    def initialzie_from_set(self, publisher, year_string, set_code):
        self._fail("set-style UCIs are disabled in v1.0 card storage")

    def getSetUCIString(self):
        if self.is_source_registry_uci:
            return f"{self.publisher}{self.type_code}{self.set_code}"
        return f"{self.publisher}{self.type_code}{self.date_string}{self.identifier}"

    def getCardUCIString(self):
        if self.is_source_registry_uci:
            return f"{self.publisher}{self.type_code}{self.set_code}#{self.number}{self.language}"
        return f"{self.publisher}{self.type_code}{self.date_string}{self.identifier}#{self.number}{self.language}"

class ColorInfo:
    def __init__(self, uci, color):
        self.uci = uci
        self.color = color

class CoordsInfo:
    def __init__(self, uci, coords):
        self.uci = uci
        self.coords = coords
 
class OCRInfo:
    def __init__(self, uci, ocr_string):
        self.uci = uci
        self.ocr_data = ocr_string

class CardInfo:
    def __init__(self, uci, card_name, card_type,set_name, card_uri, card_file_name, image_uri_cropped):
        self.uci = uci
        self.set_name = set_name
        self.card_name = card_name
        self.card_uri = card_uri
        self.card_file_name = card_file_name
        self.cf_card_type = card_type
        self.image_uri_cropped = image_uri_cropped
        self.uci_string = uci.getCardUCIString()

    def getChecklistString(self):
        checklist_line = urllib.parse.quote(self.uci.getCardUCIString()) + ',' + urllib.parse.quote(self.card_name) + ',' + urllib.parse.quote(self.cf_card_type) + ',' + urllib.parse.quote(self.set_name) + ',' + self.card_uri + ',' + urllib.parse.quote(self.card_file_name) + ',' + self.image_uri_cropped + "\n"
        return checklist_line


    def getDatabaeCardCSVString(self):
        database_string =  urllib.parse.quote(self.uci.getCardUCIString())+ ',' + urllib.parse.quote(self.card_name) + "\n"
        return database_string
    
    def getDatabaeSetCSVString(self):
        database_string =  urllib.parse.quote(self.uci.getSetUCIString())+ ',' + urllib.parse.quote(self.set_name) + "\n"
        return database_string


    def getJSONString(self):
        import json
        json_object = {}
        json_object["set_name"] = urllib.parse.quote(self.set_name)
        json_object["card_name"] = urllib.parse.quote(self.card_name)
        json_object["card_type"] = urllib.parse.quote(self.cf_card_type)
        json_object["uci_string"] = urllib.parse.quote(self.uci.getCardUCIString())

        return json.dumps(json_object)

    def performOCR(self):
        return self.uci.getCardUCIString() + " FAILED to run OCR"
    
    def recognizeCard(self, ocr_data):
        return "FAILED"
    
    def calculateCoordsString(self):
        return "0-0-0"

# Step 1 - The uci_data has been generated by the plugin.  It gets passed in here to save out:

# Registry
# Publishers.csv - all info we have about each publisher
#     - Name
#     - URL
#     - Code
#     - Begin Year
#     - End Year
# Publisher (Folder per Publisher - i.e. KNMI)
#     Sets.csv - all info we have about each card - indexed by set UCI
#     Cards.csv - all info we have about each set - indexed by card UCI
#     Logo.jpg - Publisher's logo
    #     Mosaics (Folder)
    #         Date Folder - Auto gen new folder for each day(2025.08.06)
    #             Folder per mosaic - named by user on submission
    #                 Source image
    #                 PFF
    #                 Printable jpg
#     Year Folders
#         Type Folder - will be one  (POKE/MAGI/POKE)
#             YEAR_UCI.XLXS - all checklists for the year (TCG.1999.KNMI.xlsx)
#             Folder Per set (named with UCI - TCG.1999.KNMI.5DS1)
    #                 SET_UCI.gltf - Checklist info with references to images inside bin
    #                 SET_UCI.bin - packed PFFs
#                 SET_UCI.png - set icon 
#TODO Need to add set icons
def zip_file(file_to_compress,output_zip_file):

    try:
        # Open the ZIP file in write mode ('w') with compression
        # zipfile.ZIP_DEFLATED is a common and widely supported compression method.
        with zipfile.ZipFile(output_zip_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
            # Add the file to the ZIP archive
            # The arcname argument allows you to specify the name of the file within the archive
            zipf.write(file_to_compress, arcname=os.path.basename(file_to_compress))
        
        print_log(f"File '{file_to_compress}' successfully compressed to '{output_zip_file}'.")

    except Exception as e:
        print_log(f"An error occurred: {e}")

    finally:
        # Clean up the dummy file
        if os.path.exists(file_to_compress):
            os.remove(file_to_compress)




async def write_excel_files(cinter, uci_data):
    print_log("write_excel_files")
    
    # UCI data is loaded from "source"
    # Now we write out data - Excel sheets, checklists and viewer database
    current_set = ""
    current_year = ""
    publisher = ""
    current_index = 1
    checklist_string = "Start"
    master_checklist_string = ""
    master_set_string = ""
    master_group_string = ""

    wb = None
    sheet = None
    card_count = 0

    print_log(f"Sorting UCI data...")
    uci_data_sorted = sorted(uci_data, key=lambda d: d.uci_string)

    print_log(f"Generating XLSX files...")
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Generating XLSX files...")
    
    for card_info in uci_data_sorted:
        
        
        # Year Change
        if str(card_info.uci.year) != current_year or card_count == len(uci_data) -1 :
            
            if current_year == "":
                current_year = str(card_info.uci.year)
            if wb != None:
                # write xlsx to disk
                year_path = os.path.join(my_registry_folder, card_info.uci.publisher, "Excel", current_year)
                os.makedirs(year_path,exist_ok=True)
                year_set_file = card_info.uci.publisher + current_year + ".xlsx"
                xlsx_path = os.path.join(year_path,year_set_file)

                print_log("Writing: " + xlsx_path)
                await cinter.cinterGeneral.send(f"{cinter.machineName}: Writing {year_set_file}")
                sheet = wb["Sheet"]
                wb.remove(sheet)
                wb.save(filename=xlsx_path)

            # create workbook
            wb = Workbook()
            current_year = str(card_info.uci.year)

        # Set Change
        if current_set != card_info.uci.set_code or card_count == len(uci_data) -1 :

            if checklist_string != "":
                print_log(f"Create Sheet {card_info.uci.set_code}")
                # create sheet in workbook
                sheet = wb.create_sheet(card_info.uci.set_code)
                sheet.title = card_info.uci.set_code
                # Add set name to top
                sheet['A1'] = card_info.set_name
                current_index = 2

            
                if checklist_string != "Start":
                    # Data
                    master_checklist_string += checklist_string
                    master_set_string = master_set_string + card_info.uci.getSetUCIString() + ',' + card_info.set_name + '\n'
                

            #End of set loop - reset
            current_set = card_info.uci.set_code
            current_lang = card_info.uci.language
            checklist_string = ""

        
        # If we have a current sheet, add the card to it
        if sheet != None:
            number_index = 'A' + f"{current_index}"
            sheet[number_index] = card_info.uci.number
            name_index = 'B' + f"{current_index}"
            sheet[name_index] = card_info.card_name
            group_index = 'C' + f"{current_index}"
            sheet[group_index] = card_info.cf_card_type
            lang_index = 'D' + f"{current_index}"
            sheet[lang_index] = card_info.uci.language
            uri_index = 'E' + f"{current_index}"
            sheet[uri_index] = card_info.card_uri
            file_name_index = 'F' + f"{current_index}"
            sheet[file_name_index] = card_info.card_file_name
            cropped_index = 'G' + f"{current_index}"
            sheet[cropped_index] = card_info.image_uri_cropped

            # Add checklists data to sheet and checklist string (number, name, type)
            checklist_string = checklist_string + card_info.getChecklistString()
            
            current_index = current_index + 1
        card_count = card_count + 1

    #registry database
    card_table_file = 'Cards.csv'
    card_table_path = os.path.join(my_registry_folder, card_info.uci.publisher, card_table_file)
    with open(card_table_path, 'w') as card_table_handler:
        card_table_handler.write(master_checklist_string)


    set_table_file = 'Sets.csv'
    set_table_path = os.path.join(my_registry_folder,card_info.uci.publisher,set_table_file)
    with open(set_table_path, 'w') as set_table_handler:
        set_table_handler.write(master_set_string)
        


#Step 2 - Load a CSV into UCIDData
async def load_database(cinter, publisher):
    """Load the current publisher Cards.csv into CardInfo records.

    Cards.csv is now a headed publisher artifact and each publisher exposes
    slightly different column names.  The old positional reader treated the
    header value ``UCI`` as a card identifier and also mapped Pokemon/YuGiOh
    columns incorrectly.  Resolve fields by header name instead.
    """
    uci_data = []
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Loading CSV {publisher}")
    csv_path = os.path.join(my_registry_folder, publisher, "Cards.csv")

    def first(row, *names):
        for name in names:
            value = row.get(name)
            if value not in (None, ""):
                return urllib.parse.unquote(str(value))
        return ""

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as csvfile:
        csv_reader = csv.DictReader(csvfile)
        if not csv_reader.fieldnames or "UCI" not in csv_reader.fieldnames:
            raise ValueError(
                f"[CinterForgeUCI][FATAL] Cards.csv missing required UCI header: {csv_path}"
            )
        for line_number, row in enumerate(csv_reader, start=2):
            uci_value = first(row, "UCI").strip()
            if not uci_value:
                raise ValueError(
                    f"[CinterForgeUCI][FATAL] Empty UCI in {csv_path}:{line_number}"
                )
            uci = UCI(uci_value)
            card_info = CardInfo(
                uci,
                first(row, "Card Name", "Name"),
                first(row, "Card Type", "CardType"),
                first(row, "Set Name", "SetName", "SetCode"),
                first(row, "Image URI", "ImageURL"),
                first(row, "Card File Name", "CardFileName"),
                first(row, "Cropped Image URI", "CroppedImageURL", "SmallImageURL"),
            )
            uci_data.append(card_info)

    await cinter.cinterGeneral.send(f"{cinter.machineName}: Loaded {len(uci_data)} cards")
    print_log(f"Loaded {len(uci_data)} cards")
    return uci_data

def registry_image_cache_dir(card_info, root):
    """Return the canonical directory for a source-registry image.

    ``root`` is the publisher/kind root, for example::

        RawImages/WIZCST/Full

    Source-registry UCIs encode ``YYYY`` at the beginning of ``set_code``.
    SCRY and PTCG use a year/set directory pair. YGDB keeps its set in the UCI
    filename and uses only the year directory.
    """
    uci = card_info.uci
    if not getattr(uci, "is_source_registry_uci", False):
        raise ValueError(
            f"registry_image_cache_dir requires a source-registry UCI: "
            f"{uci.getCardUCIString()!r}"
        )

    set_fragment = str(uci.set_code or "").strip()
    if len(set_fragment) < 5 or not set_fragment[:4].isdigit():
        raise ValueError(
            f"Source-registry UCI does not encode YYYY+set: "
            f"{uci.getCardUCIString()!r}"
        )

    year = set_fragment[:4]
    set_code = set_fragment[4:]
    if uci.type_code == "YGDB":
        return os.path.join(root, year)
    if uci.type_code in {"SCRY", "PTCG"}:
        return os.path.join(root, year, set_code)
    raise ValueError(f"Unsupported source-registry type: {uci.type_code!r}")

def registry_image_cache_path(card_info, root):
    return os.path.join(registry_image_cache_dir(card_info, root), card_info.card_file_name)


def _registry_image_download_candidates(uri):
    """Return deterministic download alternatives for one registry image URI."""
    from urllib.parse import urlsplit, urlunsplit

    original = str(uri or "").strip()
    if not original:
        return []

    candidates = [original]
    parsed = urlsplit(original)
    if parsed.scheme in {"http", "https"}:
        without_query = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        if without_query not in candidates:
            candidates.append(without_query)

        # Scryfall occasionally retires a particular cached `large` rendering
        # while the card's normal rendering remains available. Both are official
        # Scryfall image variants and are suitable as the Registry full image.
        if parsed.netloc.lower() == "cards.scryfall.io" and "/large/" in parsed.path:
            normal_path = parsed.path.replace("/large/", "/normal/", 1)
            normal_with_query = urlunsplit(
                (parsed.scheme, parsed.netloc, normal_path, parsed.query, parsed.fragment)
            )
            normal_without_query = urlunsplit(
                (parsed.scheme, parsed.netloc, normal_path, "", "")
            )
            for candidate in (normal_with_query, normal_without_query):
                if candidate not in candidates:
                    candidates.append(candidate)
    return candidates


def _download_registry_image(uri, destination_path):
    """Download one registry image atomically using deterministic source variants."""
    uri = str(uri or "").strip()
    if not uri or uri == "NOT AVAILABLE":
        raise ValueError(f"Registry image URI is unavailable for {destination_path}")

    import tempfile
    from urllib.parse import unquote, urlparse

    destination_path = os.path.realpath(destination_path)
    os.makedirs(os.path.dirname(destination_path), exist_ok=True)

    if uri.startswith("file://"):
        source_path = unquote(urlparse(uri).path)
        if not os.path.isfile(source_path):
            raise FileNotFoundError(f"Registry source image is missing: {source_path}")
        import shutil
        shutil.copy2(source_path, destination_path)
        return

    headers = {
        "User-Agent": "CinterForge-Registry/1.0 (+https://ucreg.io)",
        "Accept": "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5",
    }
    errors = []
    for candidate_uri in _registry_image_download_candidates(uri):
        for attempt in range(1, 4):
            temp_path = ""
            try:
                response = requests.get(
                    candidate_uri,
                    headers=headers,
                    timeout=(15, 90),
                    allow_redirects=True,
                )
                response.raise_for_status()
                payload = response.content
                if not payload:
                    raise RuntimeError(f"Empty image response from {candidate_uri}")
                content_type = str(response.headers.get("Content-Type", "")).lower()
                if content_type and not content_type.startswith("image/"):
                    raise RuntimeError(
                        f"Unexpected content type {content_type!r} for registry image {candidate_uri}"
                    )
                with tempfile.NamedTemporaryFile(
                    mode="wb", delete=False, dir=os.path.dirname(destination_path), prefix=".registry-image-"
                ) as temp_file:
                    temp_path = temp_file.name
                    temp_file.write(payload)
                    temp_file.flush()
                    os.fsync(temp_file.fileno())
                os.replace(temp_path, destination_path)
                return candidate_uri
            except Exception as exc:
                errors.append(f"{candidate_uri}: {exc}")
                if temp_path and os.path.exists(temp_path):
                    os.unlink(temp_path)
                if attempt < 3:
                    time.sleep(float(attempt))

    detail = " | ".join(errors[-8:])
    raise RuntimeError(
        f"Failed to download registry image {uri} -> {destination_path}: {detail}"
    )

# Step 3 - With CSV data loaded, we can retrieve any missing the images and stage them
async def download_images_to(cinter, uci_data, card_folder):
    """Download all missing full images; one stale remote must not stop the batch."""
    print_log("download_images_to " + card_folder)
    attempted = 0
    downloaded = 0
    failures = []
    for card_info in uci_data:
        image_path = registry_image_cache_path(card_info, card_folder)
        if os.path.isfile(image_path):
            continue
        attempted += 1
        try:
            resolved_uri = _download_registry_image(card_info.card_uri, image_path)
            downloaded += 1
            if downloaded % 25 == 0:
                print_log(
                    f"Registry full image downloads attempted={attempted} "
                    f"downloaded={downloaded} failed={len(failures)} latest={resolved_uri}"
                )
                await cinter.cinterGeneral.send(
                    f"{cinter.machineName}: Downloaded {downloaded} missing registry images"
                )
        except Exception as exc:
            failures.append((card_info.card_file_name, card_info.card_uri, str(exc)))
            print_log(
                f"Registry full image download failed card={card_info.card_file_name} "
                f"uri={card_info.card_uri} error={exc}"
            )
        time.sleep(0.01)

    print_log(
        f"Registry full image download complete attempted={attempted} "
        f"downloaded={downloaded} failed={len(failures)}"
    )
    return {"attempted": attempted, "downloaded": downloaded, "failures": failures}


async def download_cropped_images_to(cinter, uci_data, card_folder):
    """Download or derive missing cropped images; one bad record must not stop the registry."""
    attempted = 0
    downloaded = 0
    derived = 0
    failures = []
    for card_info in uci_data:
        cropped_image_path = registry_image_cache_path(card_info, card_folder)
        if os.path.isfile(cropped_image_path):
            continue

        attempted += 1
        cropped_uri = str(card_info.image_uri_cropped or "").strip()
        try:
            if cropped_uri and cropped_uri != "NOT AVAILABLE":
                try:
                    if (downloaded + 1) % 10 == 0:
                        print_log(f"Downloading {cropped_uri}")
                        await cinter.cinterGeneral.send(
                            f"{cinter.machineName}: Downloading {os.path.basename(cropped_image_path)}"
                        )
                    _download_registry_image(cropped_uri, cropped_image_path)
                    downloaded += 1
                    continue
                except Exception as exc:
                    print_log(
                        f"Registry cropped image download failed; deriving locally "
                        f"card={card_info.card_file_name} uri={cropped_uri} error={exc}"
                    )

            images_path = os.path.join(my_raw_images_folder, card_info.uci.publisher, "Full")
            cropped_path = os.path.join(my_raw_images_folder, card_info.uci.publisher, "Cropped")
            print_log(f"Cropping {card_info.card_file_name}")
            await cinter.cinterGeneral.send(f"{cinter.machineName}: Cropping {card_info.card_file_name}")
            await crop_image(cinter, card_info, cropped_path, images_path)
            if not os.path.isfile(cropped_image_path):
                raise RuntimeError("crop completed without producing the canonical cropped image")
            derived += 1
        except Exception as exc:
            failures.append((card_info.card_file_name, cropped_uri, str(exc)))
            print_log(
                f"Registry cropped image acquisition failed card={card_info.card_file_name} "
                f"uri={cropped_uri} error={exc}"
            )
        time.sleep(0.01)

    print_log(
        f"Registry cropped image acquisition complete attempted={attempted} "
        f"downloaded={downloaded} derived={derived} failed={len(failures)}"
    )
    return {
        "attempted": attempted,
        "downloaded": downloaded,
        "derived": derived,
        "failures": failures,
    }



def _registry_url_basename(value):
    try:
        from urllib.parse import unquote, urlparse
        path = urlparse(str(value or "")).path
        return unquote(os.path.basename(path))
    except Exception:
        return ""


def _registry_migration_roots(publisher, image_kind, destination_root):
    """Return non-overlapping roots that may contain legacy registry images."""
    # The canonical destination was already checked card-by-card. Recursively
    # scanning it cannot find a missing canonical filename and previously caused
    # million-file rescans. Only inspect genuinely separate legacy roots.
    roots = [
        os.path.join(my_raw_images_folder_old, publisher, image_kind)
        if "my_raw_images_folder_old" in globals()
        else "",
        os.path.join(my_raw_images_folder_old, publisher)
        if "my_raw_images_folder_old" in globals()
        else "",
    ]
    destination_real = os.path.realpath(destination_root)

    normalized = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        real = os.path.realpath(root)
        if real == destination_real or real.startswith(destination_real + os.sep):
            continue
        if real not in normalized:
            normalized.append(real)

    # Never recursively scan a child and then its parent (or vice versa).
    # Keep the shallowest roots only so each file is visited at most once.
    result = []
    for root in sorted(normalized, key=lambda value: (value.count(os.sep), len(value))):
        if any(root == kept or root.startswith(kept + os.sep) for kept in result):
            continue
        result.append(root)
    return result


def _build_registry_legacy_image_index(
    publisher,
    image_kind,
    destination_root,
    wanted_names,
    progress_interval=25000,
):
    """Scan legacy image roots once and index only filenames still needed."""
    wanted = {name for name in wanted_names if name}
    index = {}
    if not wanted:
        return index

    roots = _registry_migration_roots(publisher, image_kind, destination_root)
    print_log(
        f"Registry image migration indexing kind={image_kind} "
        f"wanted_names={len(wanted)} roots={len(roots)}"
    )

    scanned = 0
    for root in roots:
        print_log(f"Registry image migration scanning {root}")
        for current_root, _dirs, files in os.walk(root):
            scanned += len(files)
            for filename in files:
                if filename not in wanted or filename in index:
                    continue
                index[filename] = os.path.join(current_root, filename)
            if scanned and scanned % progress_interval < len(files):
                print_log(
                    f"Registry image migration index progress kind={image_kind} "
                    f"files={scanned} matches={len(index)}/{len(wanted)}"
                )
            if len(index) == len(wanted):
                break
        if len(index) == len(wanted):
            break

    print_log(
        f"Registry image migration index complete kind={image_kind} "
        f"files={scanned} matches={len(index)}/{len(wanted)}"
    )
    return index


def copy_existing_registry_images_to_canonical_names(cinter, uci_data, image_kind, destination_root):
    """Copy legacy images to canonical UCI paths using one bounded tree scan."""
    import shutil

    pending = []
    wanted_names = set()
    publisher = ""

    for card_info in uci_data:
        publisher = publisher or card_info.uci.publisher
        expected_dir = registry_image_cache_dir(card_info, destination_root)
        expected_path = os.path.join(expected_dir, card_info.card_file_name)
        if os.path.isfile(expected_path):
            continue

        uri = card_info.card_uri if image_kind == "Full" else card_info.image_uri_cropped
        uri_basename = _registry_url_basename(uri)
        pending.append((card_info, expected_path, uri, uri_basename))
        wanted_names.add(card_info.card_file_name)
        if uri_basename:
            wanted_names.add(uri_basename)

    print_log(
        f"Registry image migration kind={image_kind} cards={len(uci_data)} "
        f"already_canonical={len(uci_data) - len(pending)} pending={len(pending)}"
    )
    if not pending:
        return 0, 0

    legacy_index = _build_registry_legacy_image_index(
        publisher,
        image_kind,
        destination_root,
        wanted_names,
    )

    copied = 0
    missing = 0
    for processed, (card_info, expected_path, uri, uri_basename) in enumerate(pending, start=1):
        source_path = ""
        if isinstance(uri, str) and uri.startswith("file://"):
            from urllib.parse import unquote, urlparse
            local_path = unquote(urlparse(uri).path)
            if os.path.isfile(local_path):
                source_path = local_path

        if not source_path:
            source_path = legacy_index.get(card_info.card_file_name, "")
        if not source_path and uri_basename:
            source_path = legacy_index.get(uri_basename, "")

        if not source_path or os.path.realpath(source_path) == os.path.realpath(expected_path):
            missing += 1
        else:
            os.makedirs(os.path.dirname(expected_path), exist_ok=True)
            shutil.copy2(source_path, expected_path)
            copied += 1

        if processed % 1000 == 0 or processed == len(pending):
            print_log(
                f"Registry image migration progress kind={image_kind} "
                f"processed={processed}/{len(pending)} copied={copied} missing={missing}"
            )

    print_log(
        f"Registry image migration complete kind={image_kind} copied={copied} "
        f"still_missing={missing} destination={destination_root}"
    )
    return copied, missing

async def update_downloaded_images(cinter,publisher):

    await cinter.cinterGeneral.send(f"{cinter.machineName}: Loading from {publisher} Excel Files...")
    print_log(f"Loading from Excel Files {publisher}")
    
    uci_data = await load_database(cinter, publisher)
    
    images_path = os.path.join(my_raw_images_folder, publisher, "Full")
    cropped_path = os.path.join(my_raw_images_folder, publisher, "Cropped")

    print_log(f"Migrating existing card images before any download...{images_path}")
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Migrating existing {publisher} card images into canonical UCI names")
    copy_existing_registry_images_to_canonical_names(cinter, uci_data, "Full", images_path)
    copy_existing_registry_images_to_canonical_names(cinter, uci_data, "Cropped", cropped_path)

    print_log(f"Downloading only still-missing card images...{images_path}")
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Downloading only missing {publisher} card images to {images_path}")

    await download_images_to(cinter, uci_data, images_path)
    await download_cropped_images_to(cinter, uci_data, cropped_path)
    
    # # Add color data to UCI data
    # print_log("Calculating card colors")
    # await cinter.cinterGeneral.send(f"{cinter.machineName}: Calculating card colors...")
    # color_index = 8
    # uci_data = await caclulate_image_colors(cinter, uci_data, cropped_path, color_index)

    # print_log("Write out registry with colors")
    # await write_excel_files(cinter, uci_data)

    print_log(f"Done Downloading missing {publisher} images!")
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Done Downloading missing {publisher} images!")
    return

# Step 4 - With images local, pack into final form
async def generate_uci_files(cinter, publisher):
    import shutil
    print_log("generate_uci_files")
    await cinter.discord_context.send(f"{cinter.machineName}: Loading {publisher} data")
    uci_data = await load_database(cinter, publisher)
    # uci_data_sorted = sorted(uci_data, key=lambda d: d['uci_string'])
    await cinter.discord_context.send(f"{cinter.machineName}: Generating {publisher} UCI files")
    curent_year = 0
    for card_info in uci_data:
        file_name = card_info.uci.getCardUCIString() + ".jpg"
        set_path_final = os.path.join(my_registry_folder, card_info.uci.publisher, "Images", card_info.uci.type_code, card_info.uci.set_code)
        dest_jpeg_path = os.path.join(set_path_final,file_name)
        
        # Make JSON and stringify
        if card_info.uci.year != curent_year:
            curent_year = card_info.uci.year
            await cinter.discord_context.send(f"{cinter.machineName}: Scanning {curent_year} for missing UCIs...")

        if not os.path.exists(dest_jpeg_path):
            json_string = card_info.getJSONString()
            src_images_path = registry_image_cache_dir(card_info, os.path.join(my_raw_images_folder, card_info.uci.publisher, "Full"))
            src_artworks_path = registry_image_cache_dir(card_info, os.path.join(my_raw_images_folder, card_info.uci.publisher, "Cropped"))
            os.makedirs(set_path_final,exist_ok=True)
            src_jpeg_path = os.path.join(src_images_path,file_name)
            artwork_path = os.path.join(src_artworks_path,file_name)
            # copy file
            print_log("Copying from " + src_jpeg_path)
            shutil.copyfile(src_jpeg_path, dest_jpeg_path)

            # write exif
            print_log("Writing exif to " + dest_jpeg_path)
            import traceback
            try:
                writeEXIF(dest_jpeg_path, json_string, artwork_path, "")
            
            except Exception as e:
                print_log("writeEXIF FAILED: " + repr(e))
                print_log(traceback.format_exc())
                raise
            try:
                await cinter.discord_context.send(f"{cinter.machineName}: Wrote {file_name} and exif")
            except:
                print_log("Discord error")
    
    try:
        await cinter.discord_context.send(f"{cinter.machineName}: UCI File Generation Complete")
    except:
        print_log("Discord error")

def generate_gltf(args, publisher,uci_data, card_extension):
    current_set = ""
    last_year = 0
    last_card_info = uci_data[0]
    first_card = True

    gltf = CinterGLTF()
    gltf.load()
    
    uci_data_sorted = sorted(uci_data, key=lambda d: d['uci_string'])
    for card_info in uci_data_sorted:
        if current_set != last_card_info.set_code or card_count == len(uci_data) -1 :
            if first_card != True:
                set_uci = card_info.uci.getSetUCIString()
                src_images_path = os.path.join(my_raw_images_folder, publisher, last_year, current_set)
                set_path_final = os.path.join(my_registry_folder, publisher, last_year, current_set)
                os.makedirs(set_path_final,exist_ok=True)
                gltf.generate_gltf(set_uci, src_images_path, set_path_final)
                

        last_year = card_info.year
        last_card_info = card_info
        first_card = False    

        card_file = card_info.uci.getCardUCIString() + card_extension
        gltf.add_image(card_file)
                

async def generate_card_pffs(cinter, publisher):
    await cinter.discord_context.send(f"{cinter.machineName}: Loading {publisher} data")
    uci_data = await load_database(cinter, publisher)
    card_extension = ".jpg"
    card_width = 750
    card_height = 1050
    art_size = (300, 300)
    await cinter.discord_context.send(f"{cinter.machineName}: Extracting {publisher} color data")
    # uci_data_sorted = sorted(uci_data, key=lambda d: d['uci_string'])
    # await cinter.discord_context.send(f"{cinter.machineName}: Sorting {publisher} color data")
    colors, numpy_colors = get_colors(uci_data)
    tree = KDTree(numpy_colors)
    uci_grid_string = ""
    count = 0
    for card_info in uci_data:
        if "en" not in card_info.uci.language:
            continue

        file_name = card_info.uci.getCardUCIString() + card_extension
        print_log(f"Analyzng {file_name}")
        cropped_image_path =os.path.join(my_raw_images_folder,publisher, "Cropped", str(card_info.uci.year), file_name)
        full_image_path = os.path.join(my_raw_images_folder,publisher, "Full", str(card_info.uci.year), file_name)

        csv_file_name = card_info.uci.getCardUCIString() + ".csv"
        zip_file_name = card_info.uci.getCardUCIString() + ".zip"
        output_csv_dir = os.path.join(my_uci_tiles_folder,publisher, str(card_info.uci.year))
        output_csv_path = os.path.join(output_csv_dir, csv_file_name)
        output_zip_path = os.path.join(output_csv_dir, zip_file_name)

        if os.path.exists(output_zip_path):
            continue

        if count%10 == 0:
            await cinter.cinterGeneral.send(f"{cinter.machineName}: Analyzng {file_name}")


        os.makedirs(output_csv_dir,exist_ok=True)

        img = Image.open(cropped_image_path)
        original_width, original_height = img.size
        crop_box = (0,0,0,0)
        if original_width < original_height:
            dx = (original_height-original_width)
            crop_box = (dx,0,dx+original_width,original_width)
        else:
            dy = (original_width-original_height)
            crop_box = (0,dy,original_height,dy+original_height)

        cropped_img = img.crop(crop_box)
        resized_image = cropped_img.resize(art_size)
        width, height = resized_image.size
        for y in range(height):
            for x in range(width):
                color = resized_image.getpixel((x,y))
                if isinstance(color,int):
                    r = color
                    g = color
                    b = color
                else:
                    r, g, b = color
                if  x > 0:
                    uci_grid_string = uci_grid_string + ","

                color_to_find = [int(r),int(g),int(b)]
                uci_string = find_color(colors, tree, numpy_colors, color_to_find)
                uci_grid_string = uci_grid_string + uci_string

            uci_grid_string = uci_grid_string + "\n"
        count = count + 1
        
        with open(output_csv_path, 'w') as csv_file:
            csv_file.write(uci_grid_string)
            csv_file.flush()
            csv_file.close()
            
        zip_file(output_csv_path,output_zip_path)
        uci_grid_string = ""
        # break
        

# generate_mosaic(input_image_name, publisher)

from PIL import Image
async def generate_mosaic(cinter, publisher, input_image_name):
    print_log("generate_mosaic")

    await cinter.discord_context.send(f"{cinter.machineName}: generate_mosaic publisher {publisher}")

    uci_data = await load_database(cinter, publisher)

    ref_image_path = os.path.join(my_registry_folder, publisher, "Mosaics", "Input", input_image_name)
    cropped_folder_path =os.path.join(my_raw_images_folder,publisher, "Cropped")
    output_path = os.path.join(my_registry_folder,publisher, "Output", input_image_name)

    colors, numpy_colors = get_colors(uci_data)
    tree = KDTree(numpy_colors)
    tile_size = 300
    # Load the image
    try:
        print_log(f"Loading {ref_image_path}")
        img = Image.open(ref_image_path)
        img.file_name = os.path.basename(ref_image_path)
        img.colors = colors
        img.tree = tree
        img.cropped_folder_path = cropped_folder_path
        img.numpy_colors = numpy_colors

    except FileNotFoundError:
        print_log("Error: Image file not found.")
        return

    # Get original dimensions
    original_width, original_height = img.size
    mosaic_width = original_width * tile_size
    mosaic_height = original_height * tile_size

    try:
        mosaic_image = Image.new('RGB', (mosaic_width, mosaic_height), color = 'black')
    except FileNotFoundError:
        print_log("Error: Could not allocate mosaic.")
        return
    print_log("Mosaic allocated.")
    # for l in range(pyramid_levels):
    for x in range(original_width):
        for y in range(original_height):
            try:
                r, g, b = mosaic_image.getpixel((x, y))
                color_to_find = [int(r),int(g),int(b)]
                
                uci_string = find_color(colors, tree, numpy_colors, color_to_find)
                file_name = uci_string + ".jpg"
                year = file_name[pub_size:pub_size+4]
                cropped_path = os.path.join(cropped_folder_path, year, file_name)

                print_log(f"Loading {cropped_path}")
                cropped_image = Image.open(cropped_path)
                resized_img = cropped_image.resize((tile_size, tile_size))
                
                
                paste_position = (x*tile_size, y*tile_size)
                mosaic_image.paste(resized_img, paste_position)
            except FileNotFoundError:
                print_log("Error: Cropped Image file not found.")
                return
            
    print_log("Writing mosaic...")
    mosaic_image.save(output_path)
    print_log("Mosaic generated.")

async def generate_mosaic_pff(cinter, publisher, input_image_name):
    from datetime import datetime
    print_log("Converting uci_data to Mosaic files...")
    
    uci_data = await load_database(cinter, publisher)

    ref_image_path = os.path.join(my_registry_folder, publisher, "Mosaics", "Input", input_image_name)
    cropped_folder_path =os.path.join(my_raw_images_folder,publisher, "Cropped")
    output_path = os.path.join(my_registry_folder,publisher, "Mosaics", "Output", input_image_name.split(".")[0])
    await ExportZoomify(cinter, uci_data,ref_image_path, cropped_folder_path, output_path)
    return 

def get_merged_ocr_data(image_path, confidence_threshold=70):
    import cv2
    import pytesseract
    import json, urllib
    from PIL import Image, ImageOps
    import pytesseract
    import pandas as pd
    """
    Performs OCR on an image and its inverted version, then merges the high-confidence results
    into a single, clean DataFrame.
    """
    # 1. Load the image using OpenCV and check if it's valid
    original_image = cv2.imread(image_path)
    if original_image is None:
        raise FileNotFoundError(
            f"Image could not be read. Please check the file path: {image_path}"
        )

    # 2. Invert the image
    inverted_image = cv2.bitwise_not(original_image)

    # 3. Perform OCR and get DataFrames
    data_original = pytesseract.image_to_data(original_image, output_type=pytesseract.Output.DATAFRAME)
    data_inverted = pytesseract.image_to_data(inverted_image, output_type=pytesseract.Output.DATAFRAME)
    
    # 4. Filter for high-confidence results and ensure a copy is used
    filtered_original = data_original[data_original['conf'] > confidence_threshold].copy()
    filtered_inverted = data_inverted[data_inverted['conf'] > confidence_threshold].copy()

    # 5. Merge the results
    merged_data = pd.concat([filtered_original, filtered_inverted], ignore_index=True)

    # 6. Clean and deduplicate the merged data
    final_data = merged_data.dropna(subset=['text'])
    
    # Drop duplicates, ensuring no modification of a copy
    final_data = final_data.drop_duplicates(subset=['text', 'left', 'top', 'width', 'height'], keep='first')
    
    return final_data

async def ocr_image(cinter, card_info, card_folder): 
    import cv2
    import pytesseract
    import json, urllib
    import platform
    if platform.system() == 'Windows':
        pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'
    from PIL import Image, ImageOps
    import pytesseract
    import pandas as pd


    card_file_name = card_info.card_file_name
    # download image uri and save to set folder using card UCI
    # os.makedirs(card_folder,exist_ok=True)
    image_path = os.path.join(card_folder,card_file_name)
    recoognize_string = "FAIL"
    if os.path.exists(image_path) and os.path.isfile(image_path):
        # print_log("OCRing " + image_path)
        # img = cv2.imread(image_path)
        # img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        # data = pytesseract.image_to_data(img_rgb, output_type=pytesseract.Output.DICT)
        # recoognize_string = urllib.parse.quote(json.dumps(data))
        # print_log(recoognize_string)
        confidence_threshold = 50
        try:
            # Get the processed DataFrame
            merged_ocr_results_df = get_merged_ocr_data(image_path)
            
            # Convert the DataFrame to a JSON-compatible string
            merged_ocr_results_json = merged_ocr_results_df.to_json(orient='records')
            
            # Print the JSON output
            # print_log("--- Merged OCR Results (JSON) ---")
            # print_log(merged_ocr_results_json)

        except FileNotFoundError as e:
            print_log(e)
        except Exception as e:
            print_log(f"An unexpected error occurred: {e}")

        recoognize_string = urllib.parse.quote(merged_ocr_results_json)


    return recoognize_string


async def ocr_registry(cinter, publishers):
    print_log("ocr_registry")
    if "+" in publishers:
        publisherArray = publishers.split("+")
    else:
        publisherArray = []
        publisherArray.append(publishers)

    

    for publisher in publisherArray:
        csv_string = ""
        current_year = 0
        csv_file = 'OCRData.csv'
        lookup_path = os.path.join(my_registry_folder,publisher,csv_file)
        # if os.path.exists(lookup_path) and os.path.isfile(lookup_path):
        #     os.remove(lookup_path)
        loaded = 0
        if os.path.exists(lookup_path):
            with open(lookup_path, 'r', encoding='utf-8') as csv_handler2:
                lines_list_readlines = csv_handler2.readlines()
                loaded = len(lines_list_readlines)
                print_log("loaded " + str(loaded))
        else:
            with open(lookup_path, 'w', encoding='utf-8') as csv_handler1:
                csv_handler1.write("")

        uci_data = await load_database(cinter, publisher)
        
        index = 0

        for card_info in uci_data:
            if(index < loaded):
                index = index + 1
                continue

            card_folder = os.path.join(my_raw_images_folder,publisher,"Full", str(card_info.uci.year))
            card_text = await ocr_image(cinter, card_info, card_folder)
            csv_string = card_info.uci.getCardUCIString() + "," + card_text + "\n"
            if hasattr(cinter,"discord_context") and current_year !=  card_info.uci.year:
                current_year = card_info.uci.year
                await cinter.discord_context.send(f"{cinter.machineName}: OCR: {card_info.uci.getSetUCIString()} ")
            # print_log(csv_string)
            with open(lookup_path, 'a', encoding='utf-8') as csv_handler:
                csv_handler.write(csv_string)
            


#Step 2 - Load a CSV into OCRDData
async def load_ocr_data(cinter, publisher):
    ocr_data = []
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Loading OCR {publisher}")
    csv_path= os.path.join(my_registry_folder,publisher,"ocr_data.csv")
    with open(csv_path, 'r') as csvfile:
        csv_reader = csv.reader(csvfile)
        for row in csv_reader:
            uci = UCI(urllib.parse.unquote(row[0]))
            ocr_data = UCI(urllib.parse.unquote(row[1]))
            ocr_info = OCRInfo(uci,urllib.parse.unquote(row[1]),ocr_data)
            ocr_data.append(ocr_info)   
    await cinter.cinterGeneral.send(f"{cinter.machineName}: Loaded {len(ocr_data)} cards ocr data")
    print_log(f"Loaded {len(ocr_data)} cards ocr data")
    return ocr_data

async def registry_templates(cinter, publishers):
    print_log("recognize_registry")
    
    if "+" in publishers:
        publisherArray = publishers.split("+")
    else:
        publisherArray = []
        publisherArray.append(publishers)

    for publisher in publisherArray:
        csv_file = 'OCRData.csv'
        csv_path = os.path.join(my_registry_folder,publisher, csv_file)
        output_dir = os.path.join(my_registry_folder,publisher,"Templates")
        parse_ocr_csv(csv_path, output_dir)

async def create_ocr_database(cinter, publishers):
    print_log("create_ocr_database")
    import pandas as pd
    import sqlite3
    db_name = "OCRDatabase.db"
    dest_path = os.path.join(my_registry_folder, db_name)
    
    if "+" in publishers:
        publisherArray = publishers.split("+")
    else:
        publisherArray = []
        publisherArray.append(publishers)
    csvs = []
    for publisher in publisherArray:
        csv_path = os.path.join(my_registry_folder,publisher,"OCRData.csv")
        csvs.append(pd.read_csv(csv_path))
        
    combined_df = pd.concat(csvs, ignore_index=True)
    conn = sqlite3.connect(dest_path)
    table_name = 'ocr_data'
    combined_df.to_sql(table_name, conn, if_exists='replace', index=False)
    conn.close()

    print_log(f"Database '{db_name}' created with table '{table_name}' from the three CSV files.")

async def recognize_registry(cinter, publishers):
    print_log("recognize_registry")
    
    if "+" in publishers:
        publisherArray = publishers.split("+")
    else:
        publisherArray = []
        publisherArray.append(publishers)

    csv_string = ""
    for publisher in publisherArray:
        uci_data = await load_database(cinter, publisher)
        ocr_data = await load_ocr_data(cinter, publisher)
        for uci_info in uci_data:
            csv_string += uci_info.recognizeCard(ocr_data)

        csv_file = 'OCRData.csv'
        lookup_path = os.path.join(my_registry_folder,csv_file)
        with open(lookup_path, 'w', encoding='utf-8') as csv_handler:
            csv_handler.write(csv_string)

async def generate_registry_colors(cinter, publishers):
    print_log(f"generate_registry_colors {publishers}")
    if "+" in publishers:
        publisherArray = publishers.split("+")
    else:
        publisherArray = []
        publisherArray.append(publishers)

    csv_string = ""
    for publisher in publisherArray:
        print_log("generate_registry_colors " + publisher)
        uci_data = await load_database(cinter, publisher)
        for card_info in uci_data:
            card_folder = "" #path to get images
            card_folder = os.path.join(my_raw_images_folder,publisher,"Full", str(card_info.uci.year))
            card_color = await caclulate_image_color(cinter, card_info, card_folder)
            csv_string += card_info.uci.getCardUCIString() + "," + card_color + "\n"
            if hasattr(cinter,"discord_context"):
                await cinter.discord_context.send(f"{cinter.machineName}: Color: " + csv_string)

        csv_file = 'colors.csv'
        lookup_path = os.path.join(my_registry_folder,csv_file)
        with open(lookup_path, 'w', encoding='utf-8') as csv_handler:
            csv_handler.write(csv_string)

async def generate_registry_coords(cinter, publishers):
    print_log("generate_registry_coords")
    if "+" in publishers:
        publisherArray = publishers.split("+")
    else:
        publisherArray = []
        publisherArray.append(publishers)

    csv_string = ""
    for publisher in publisherArray:
        uci_data = await load_database(cinter, publisher)
        for card_info in uci_data:
            csv_string += card_info.calculateCoordsString()

        csv_file = 'coords.csv'
        lookup_path = os.path.join(my_registry_folder,csv_file)
        with open(lookup_path, 'w', encoding='utf-8') as csv_handler:
            csv_handler.write(csv_string)
        


async def generate_data_csv(cinter, publishers):
	# UCI data is loaded from "source"
	# Download any missing images into a "cache" area
    publisherArray = publishers.split("+")
    csv_string = ""
    for publisher in publisherArray:
        uci_data = await load_database(cinter, publisher)
        for card_info in uci_data:
            csv_string += card_info.getChecklistString()
            
    database_file = 'database.csv'
    zip_file_name = 'database.zip'
    lookup_path = os.path.join(my_registry_folder,database_file)
    zip_path = os.path.join(my_registry_folder,zip_file_name)
    with open(lookup_path, 'w', encoding='utf-8') as lookup_file_handler:
        lookup_file_handler.write(csv_string)
    
    zip_file(lookup_path,zip_path)


def find_all_values(data):
    """Recursively finds all possible values for each property in a JSON object."""
    property_values = {}

    def _traverse(obj,parent):
        if isinstance(obj, dict):
            for key_i, value in obj.items():
                if parent != "":
                    key = f"{parent}.{key_i}"
                else:
                    key = key_i

                if key not in property_values:
                    property_values[key] = set()
                
                if isinstance(value, (dict)):
                    _traverse(value,key)  # Recurse for nested objects/arrays
                elif isinstance(value, (list)):
                    for item in value:
                        if isinstance(item, (dict)):
                            _traverse(item,key)  # Recurse for nested objects/arrays
                        elif isinstance(item, (list)):
                            for list_item in item:
                                property_values[key].add(str(list_item))
                        else:
                            property_values[key].add(str(item))
                else:
                    property_values[key].add(str(value))
        elif isinstance(obj, list):
            for item in obj:
                _traverse(item,parent)  # Recurse for items in arrays

    _traverse(data,"")



    return {key: list(values) for key, values in property_values.items()} # Convert sets to lists for output

def write_all_values(json_data, output_folder):
    all_values = find_all_values(json_data)
    for prop, values in all_values.items():
        my_prop_path=os.path.join(output_folder,f"{prop}.csv")
        try:
            if len(values) > 0:
                with open(my_prop_path, "w", encoding='utf-8') as file:
                    sorted = []
                    for value in values:
                        sorted.append(value)
                    sorted.sort()
                    for value2 in sorted:
                        new_value = value2.replace("\n","<BR>")
                        new_value = value2.replace(",","<CA>")
                        file.write(f"{new_value}\n") 
        except:
            print_log(f"write_all_values Error")
        finally:
            continue
        # print_log(f"Property: '{prop}', Possible Values: {values}")




# ---------------------------
# Helpers
# ---------------------------

def _as_int(v, default=0) -> int:
    try:
        return int(v)
    except Exception:
        return default

def bbox_from_row(r: Dict[str, Any]) -> Tuple[int, int, int, int]:
    l = _as_int(r.get("left", 0))
    t = _as_int(r.get("top", 0))
    w = _as_int(r.get("width", 0))
    h = _as_int(r.get("height", 0))
    return (l, t, l + w, t + h)

def merge_bbox(b1: Union[Tuple[int, int, int, int], None],
               b2: Union[Tuple[int, int, int, int], None]) -> Union[Tuple[int, int, int, int], None]:
    if b1 is None:
        return b2
    if b2 is None:
        return b1
    l1, t1, r1, btm1 = b1
    l2, t2, r2, btm2 = b2
    return (min(l1, l2), min(t1, t2), max(r1, r2), max(btm1, btm2))

def bbox_of_rows(rows: List[Dict[str, Any]]) -> Tuple[int, int, int, int]:
    bb = None
    for r in rows:
        bb = merge_bbox(bb, bbox_from_row(r))
    if bb is None:
        return (0, 0, 0, 0)
    return bb

def group_key(r: Dict[str, Any], keys: Tuple[str, ...]) -> Tuple[int, ...]:
    return tuple(_as_int(r.get(k, 0)) for k in keys)

def make_color(hex_str: str) -> Dict[str, int]:
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:  # short #rgb
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        s = "000000"
    return {"r": int(s[0:2], 16), "g": int(s[2:4], 16), "b": int(s[4:6], 16)}

def clamp(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, v))


# ---------------------------
# Layer builders
# ---------------------------

def background_image_layer(path: Path, w: int, h: int) -> Dict[str, Any]:
    return {
        "name": "Background Image",
        "kind": "pixel",
        "left": 0, "top": 0, "right": w, "bottom": h,
        "visible": True, "opacity": 255,
        "file": str(os.path.basename(path))  # path to background image on disk - only keep filename
    }

def solid_rect_layer(name: str, bbox: Tuple[int, int, int, int],
                     color_hex: str, alpha: int = 64, visible: bool = True) -> Dict[str, Any]:
    l, t, r, b = bbox
    return {
        "name": name,
        "kind": "solidcolorfill",
        "left": l, "top": t, "right": r, "bottom": b,
        "visible": bool(visible),
        "opacity": clamp(alpha, 0, 255),
        "color": make_color(color_hex)
    }

def text_layer(name: str, bbox: Tuple[int, int, int, int], text: str,
               font: str = "Helvetica", color_hex: str = "#000000") -> Dict[str, Any]:
    l, t, r, b = bbox
    h = max(1, b - t)
    # Derive font size from bbox height
    font_size = max(6, round(h * 0.8))
    return {
        "name": name,
        "kind": "type",
        "left": l, "top": t, "right": r, "bottom": b,
        "visible": True, "opacity": 255,
        "text": text,
        "textStyle": {
            "font": font,
            "size": font_size,
            "color": make_color(color_hex),
            "alignment": "left"
        }
    }

def group_layer(name: str, bbox: Tuple[int, int, int, int], children: List[Dict[str, Any]],
                visible: bool = True) -> Dict[str, Any]:
    l, t, r, b = bbox
    return {
        "name": name,
        "kind": "group",
        "left": l, "top": t, "right": r, "bottom": b,
        "visible": bool(visible),
        "opacity": 255,
        "layers": children
    }

def parse_ocr_csv(csv_path, output_dir):
    #!/usr/bin/env python3
    import csv
    import json
    import os
    import urllib.parse

    # Create output directory if needed
    os.makedirs(output_dir, exist_ok=True)

    # Read and process the CSV
    with open(csv_path, newline='', encoding='utf-8') as f:
        reader = csv.reader(f)
        for row in reader:
            if len(row) < 2:
                continue  # skip bad rows

            file_name = row[0].strip()
            encoded_json = row[1].strip()

            try:
                # Decode URL-encoded JSON text
                decoded = urllib.parse.unquote(encoded_json)

                # Parse JSON to verify and pretty-print
                data = json.loads(decoded)

                # Save to individual JSON file
                uci = UCI(file_name)
                out_path_year = os.path.join(output_dir, str(uci.year))
                os.makedirs(out_path_year, exist_ok=True)
                out_path = os.path.join(out_path_year, f"{file_name}.json")
                psd_json_path = os.path.join(out_path_year, f"{file_name}.psd.json")
                
                with open(out_path, "w", encoding="utf-8") as out_f:
                    json.dump(data, out_f, ensure_ascii=False, indent=2)
                    
					
                jpeg_path = os.path.join(os.path.join(my_data_folder, "RawImages"),uci.publisher,"Full",str(uci.year),f"{file_name}.jpg")
                convert_tesseract_to_layers(out_path,psd_json_path,jpeg_path)
                # print_log(f" Wrote {out_path}")
                    
            except Exception as e:
                print_log(f"❌ Error on {file_name}: {e}")

    print_log("Done.")
# ---------------------------
# Core conversion
# ---------------------------

def convert_tesseract_to_layers(input_path: str,
                                output_path: str,
                                background_path: str,
                                font: str = "Helvetica",
                                word_color: str = "#00FF00",
                                par_color: str = "#0000FF",
                                line_color: str = "#FF0000",
                                par_alpha: int = 40) -> None:
    """
    Convert a Tesseract 'dictionary' JSON into a composite JSON with:
      - background image (bottom layer)
      - block solidcolorfill layers
      - paragraph solidcolorfill layers
      - line text layers (font sized from line bbox height)
    Canvas size is taken from the background image (no padding).
    """
    in_path = Path(input_path)
    out_path = Path(output_path)
    bg_path = Path(background_path)

    if not in_path.exists():
        raise FileNotFoundError(f"Input JSON not found: {in_path}")
    if not bg_path.exists():
        raise FileNotFoundError(f"Background image not found: {bg_path}")

    # Load OCR dict-json
    data = json.loads(in_path.read_text(encoding="utf-8"))

    # Canvas size from background image
    with Image.open(bg_path) as im:
        canvas_w, canvas_h = im.size

    # Start with background
    layers: List[Dict[str, Any]] = [background_image_layer(bg_path, canvas_w, canvas_h)]

    n_boxes = len(data['level'])
    
    word_boxes = []
    words = []
    line_boxes = {}
    paragraph_boxes = {}

    for i in range(n_boxes):
        if data['conf'][i] > 25 and len(data['text'][i].strip()) > 0:
            x, y, w, h = (data['left'][i], data['top'][i], data['width'][i], data['height'][i])
            # print_log(f"Box {(x, y, w, h)}")
            r = w+x
            b = h+y
            word_boxes.append((x, y, r, b ))
            words.append(data['text'][i])
            # print_log(data['text'][i])

            line_num = str(data['line_num'][i])
            if line_num not in line_boxes:
                line_boxes[line_num] = []
            line_boxes[line_num].append((x, y, r, b))
            
            par_num = data['par_num'][i]
            if par_num not in paragraph_boxes:
                paragraph_boxes[par_num] = []
            paragraph_boxes[par_num].append((x, y, r, b))
    
    word_index = 0
    
    for (x, y, r, b) in word_boxes:
        if(words[word_index] == ""):
            word_index = word_index + 1
            continue

        layers.append(
            solid_rect_layer(
                name=f"Word Bounds {x, y, r, b} ",
                bbox=(x, y, r, b),
                color_hex=word_color,
                alpha=1.0,
                visible=True
            )
        )

        layers.append(
            text_layer(
                name=f"Text {words[word_index]}",
                bbox=(x, y, r, b),
                text=words[word_index],
                font=font,
                color_hex=word_color
            )
        )
        word_index = word_index + 1
        # print_log(f"Word Bounds {x, y, w, h}")

    for box_id in line_boxes:       
        # print_log(f"{line_boxes[box_id]}")
        if(len(line_boxes[box_id][0]) != 4):
            word_index = word_index + 1
            continue
        (mx,my,mr,mb) = line_boxes[box_id][0]

        for (x, y, r, b) in line_boxes[box_id]:
            if mx > x:
                mx = x
            if my > y:
                my = y
            if mr < r:
                mr = r
            if mb < b:
                mb = b

        layers.append(
            solid_rect_layer(
                name=f"Line Bounds {mx, my, mr, mb}",
                bbox=(mx, my, mr, mb),
                color_hex=line_color,
                alpha=1.0,
                visible=True
            )
        )
        # print_log(f"Line Bounds {mx, my, mw, mh}")

    for box_id in paragraph_boxes:
        # print_log(f"{paragraph_boxes[box_id]}")
        if(len(paragraph_boxes[box_id][0]) != 4):
            word_index = word_index + 1
            continue
        (mx, my, mr, mb) = paragraph_boxes[box_id][0]

        for (x, y, r, b) in paragraph_boxes[box_id]:
            if mx > x:
                mx = x
            if my > y:
                my = y
            if mr < r:
                mr = r
            if mb < b:
                mb = b

        layers.append(
            solid_rect_layer(
                name=f"Paragraph Bounds {mx, my, mr, mb}",
                bbox=(mx, my, mr, mb),
                color_hex=par_color,
                alpha=1.0,
                visible=True
            )
        )
        # print_log(f"Paragraph Bounds {mx, my, mw, mh}")
        
    # Final document
    result = {
        "document": {
            "name": Path(input_path).stem,
            "left": 0, "top": 0, "right": canvas_w, "bottom": canvas_h
        },
        "layers": layers
    }

    out_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print_log(f"✅ Wrote {out_path}\n   Canvas: {canvas_w}x{canvas_h}\n   Background: {bg_path}")

def compress_jpeg(image):
    from PIL import Image
    import io
    in_memory_file = io.BytesIO()
    image.save(in_memory_file, format="JPEG", quality=80)
    jpeg_data = in_memory_file.getvalue()
    size_bytes = in_memory_file.getbuffer().nbytes

    # print_log(f"compress_jpeg {size_bytes} length")

    return jpeg_data, size_bytes

def _json_blob_envelope_bytes(name, data):
    envelope = {
        "__cinter_json_blob__": True,
        "name": str(name),
        "data": data
    }
    return json.dumps(envelope, ensure_ascii=False).encode("utf-8")

def _file_bytes_to_data_url(file_name, file_bytes):
    mime, _ = mimetypes.guess_type(file_name)
    if not mime:
        mime = "application/octet-stream"
    b64 = base64.b64encode(file_bytes).decode("ascii")
    return f"data:{mime};base64,{b64}"

def _guess_asset_role(path_value, mime):
    lower_path = str(path_value).lower()
    if lower_path.endswith(("manifest.json", "package_manifest.json")):
        return "package-manifest"
    if mime == "application/json":
        if "template" in lower_path:
            return "template-definition"
        if "ui" in lower_path:
            return "ui-schema"
        return "json"
    if mime.startswith("image/"):
        if "thumb" in lower_path:
            return "thumbnail"
        if "art" in lower_path:
            return "artwork"
        return "image"
    if mime.startswith("audio/"):
        return "audio"
    if mime in ("model/vnd.usdz+zip", "model/usd", "model/gltf+json") or lower_path.endswith((".usdz", ".glb", ".gltf")):
        return "model"
    if mime in ("text/javascript", "application/javascript") or lower_path.endswith((".js", ".mjs")):
        return "runtime-script"
    return "resource"

def _build_package_manifest(zip_path, card_json, asset_list, preferred_json):
    zip_stem = Path(zip_path).stem
    plugin_id = ""
    plugin_version = ""
    if isinstance(card_json, dict):
        plugin_id = str(card_json.get("plugin_id") or card_json.get("template_name") or "")
        plugin_version = str(card_json.get("plugin_version") or card_json.get("version") or "")

    entrypoints = {}
    if preferred_json:
        # Authoritative PSD-generated properties/template JSON. This is design
        # data, not a heuristic. Readers must use this explicit entrypoint and
        # fail loudly if it is missing or invalid.
        entrypoints["properties_json"] = preferred_json
        entrypoints["template_properties_json"] = preferred_json
        entrypoints["definition"] = preferred_json

    js_candidates = [a["path"] for a in asset_list if a.get("mime") in ("text/javascript", "application/javascript") or str(a.get("path", "")).lower().endswith((".js", ".mjs"))]
    if js_candidates:
        entrypoints["runtime_script"] = js_candidates[0]

    roles = {}
    for asset in asset_list:
        role = str(asset.get("role") or "").strip()
        path_value = str(asset.get("path") or "").strip()
        if not role or not path_value:
            continue
        roles.setdefault(role, []).append(path_value)

    return {
        "format": "cinterforge.package_manifest",
        "version": "0.1",
        "package_id": str(card_json.get("card_id") if isinstance(card_json, dict) and card_json.get("card_id") else zip_stem),
        "plugin_id": plugin_id,
        "plugin_version": plugin_version,
        "entrypoints": entrypoints,
        "roles": roles
    }

def _build_embedded_template_blobs(zip_path, card_json):
    template_json = None
    asset_list = []
    preferred_json = None

    with zipfile.ZipFile(zip_path, "r") as zip_file:
        zip_names = [name for name in zip_file.namelist() if not name.endswith("/")]
        zip_stem = Path(zip_path).stem.lower()

        json_candidates = [name for name in zip_names if name.lower().endswith(".json")]

        for name in json_candidates:
            if Path(name).stem.lower() == zip_stem:
                preferred_json = name
                break

        # Data JSON is not a template definition. Never misclassify the
        # first unrelated update-data JSON file as compositor properties.

        if preferred_json:
            with zip_file.open(preferred_json, "r") as json_file:
                template_json = json.loads(json_file.read().decode("utf-8"))

        for name in zip_names:
            with zip_file.open(name, "r") as asset_file:
                asset_bytes = asset_file.read()
            mime, _ = mimetypes.guess_type(name)
            if not mime:
                mime = "application/octet-stream"
            role = _guess_asset_role(name, mime)
            asset_type = "image" if mime.startswith("image/") else ("json" if mime == "application/json" else "file")
            if preferred_json and name == preferred_json:
                # Explicitly tag the PSD-generated properties JSON. Do not make
                # readers guess among card_json, package_manifest, asset lists,
                # or other runtime JSON files.
                role = "properties-json"
                asset_type = "properties_json"
            asset_list.append({
                "id": name,
                "path": name,
                "name": Path(name).name,
                "mime": mime,
                "kind": "json" if asset_type == "properties_json" else asset_type,
                "type": asset_type,
                "role": role,
                "encoding": "data-url",
                "size": len(asset_bytes),
                "dataUrl": _file_bytes_to_data_url(name, asset_bytes)
            })

    blob_bytes = []
    if isinstance(card_json, dict):
        blob_bytes.append(_json_blob_envelope_bytes("card_json", card_json))
    if template_json is not None:
        blob_bytes.append(_json_blob_envelope_bytes("template_json", template_json))
    if asset_list:
        blob_bytes.append(_json_blob_envelope_bytes("asset_list", asset_list))
        blob_bytes.append(_json_blob_envelope_bytes("package_manifest", _build_package_manifest(zip_path, card_json, asset_list, preferred_json)))

    return blob_bytes



def _safe_payload_relpath(value):
    text = str(value or "").replace("\\", "/").strip()
    if not text:
        return ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    text = text.lstrip("/")
    parts = []
    for part in text.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            continue
        parts.append(part)
    return "/".join(parts)


def _guess_generated_asset_role(path_value, mime):
    lower = str(path_value or "").lower()
    if lower.endswith("shadowbox/shadowbox_manifest.json") or lower.endswith("shadowbox_manifest.json"):
        return "shadowboxManifest"
    if lower.endswith("panorama_ios_handoff_manifest.json"):
        return "panoramaManifest"
    if lower.endswith("panorama_asset_list.json"):
        return "workflowManifest"
    if lower.endswith("generatepano.used.json") or lower.endswith("generatepano.json"):
        return "panoramaGeneratorConfig"
    if "panorama_background" in lower:
        return "panoramaBackground"
    if "panorama_depth_preview" in lower:
        return "panoramaDepthPreview"
    if "panorama_depth" in lower:
        return "panoramaDepth"
    if lower.endswith(".mcworld"):
        return "craftmasterMcworld"
    if "poi" in lower and lower.endswith(".json"):
        return "craftmasterPoiJson"
    if "world" in lower and lower.endswith(".json"):
        return "craftmasterWorldJson"
    if "depth" in lower:
        return "craftmasterDepthMap" if "craft" in lower or "map" in lower else "shadowboxLayer"
    if "map" in lower:
        return "craftmasterMap"
    if "/composite/layers/" in lower:
        return "shadowboxLayer"
    if "/composite/" in lower:
        return "shadowboxCompositeAsset"
    if lower.endswith(".json"):
        return "workflowManifest"
    return _guess_asset_role(path_value, mime)


def _generated_asset_progress_root_from_card_path(card_jpeg_path):
    try:
        cur = Path(card_jpeg_path).resolve()
        for parent in [cur.parent] + list(cur.parents):
            if parent.name == "Cards":
                return str(parent.parent / "Progress" / "Images")
            if (parent / "Progress" / "Images").exists():
                return str(parent / "Progress" / "Images")
    except Exception:
        pass
    return ""




def _find_first_jpeg_eoi(data):
    try:
        idx = data.find(b"\xff\xd9")
        return idx + 2 if idx >= 0 else len(data)
    except Exception:
        return len(data)


def _jpeg_visible_bytes(path):
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(b"\xff\xd8"):
        return data
    return data[:_find_first_jpeg_eoi(data)]


def _jpeg_bytes_with_user_comment_preserve_pixels(path, comment_str):
    """Return visible JPEG bytes with updated EXIF UserComment, without re-rendering pixels.

    The frontend is the card renderer.  The backend must preserve that rendered
    JPEG face exactly and only replace/add the APP1 EXIF segment that points to
    the appended CinterForge payload.  Re-saving through Pillow can change or,
    with some canvas/upload edge cases, lose the visible card render.
    """
    import piexif

    data = _jpeg_visible_bytes(path)
    if not data.startswith(b"\xff\xd8"):
        # Fallback for non-JPEG inputs; callers normally send JPEG card renders.
        return data

    exif_ifd = {piexif.ExifIFD.UserComment: str(comment_str).encode("utf-8")}
    exif_dict = {"0th": {}, "Exif": exif_ifd, "1st": {}, "thumbnail": None, "GPS": {}}
    exif_payload = piexif.dump(exif_dict)
    app1 = b"\xff\xe1" + (len(exif_payload) + 2).to_bytes(2, "big") + exif_payload

    out = bytearray()
    out.extend(data[:2])  # SOI
    pos = 2
    inserted = False

    # Preserve all existing segments except EXIF APP1.  Insert the new EXIF
    # before the first non-SOI segment we keep so image scan data is untouched.
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]

        # Stop before SOS/EOI/standalone markers; append the rest unchanged.
        if marker in (0xDA, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            break

        seg_len = int.from_bytes(data[pos + 2:pos + 4], "big")
        if seg_len < 2 or pos + 2 + seg_len > len(data):
            break
        seg = data[pos:pos + 2 + seg_len]

        is_exif_app1 = marker == 0xE1 and seg[4:10] == b"Exif\x00\x00"
        if not inserted:
            out.extend(app1)
            inserted = True
        if not is_exif_app1:
            out.extend(seg)
        pos += 2 + seg_len

    if not inserted:
        out.extend(app1)
    out.extend(data[pos:])
    return bytes(out)

def _generated_asset_list_candidates(card_json, card_jpeg_path):
    candidates = []
    def add(value):
        text = str(value or "").strip()
        if text and text not in candidates:
            candidates.append(text)
    if isinstance(card_json, dict):
        for key in (
            "generated_asset_list_path", "generated_assets_path", "asset_list_path",
            "panorama_asset_list", "panorama_asset_list_path",
            "shadowbox_panorama_asset_list_json", "shadowbox_panorama_asset_list",
        ):
            add(card_json.get(key))
        meta = card_json.get("metadata") if isinstance(card_json.get("metadata"), dict) else None
        if meta:
            for key in (
                "generated_asset_list_path", "generated_assets_path", "asset_list_path",
                "panorama_asset_list", "panorama_asset_list_path",
                "shadowbox_panorama_asset_list_json", "shadowbox_panorama_asset_list",
            ):
                add(meta.get(key))
    progress_root = _generated_asset_progress_root_from_card_path(card_jpeg_path)
    if progress_root:
        add(os.path.join(progress_root, "shadowbox", "panorama", "panorama_asset_list.json"))
        add(os.path.join(progress_root, "panorama_ios_handoff_manifest.json"))
        add(os.path.join(progress_root, "shadowbox", "shadowbox_manifest.json"))
    return candidates


def _resolve_generated_asset_path(path_value, base_dirs):
    text = str(path_value or "").strip()
    if not text:
        return ""
    if text.startswith("file://"):
        text = text[7:]
    text = text.split("?", 1)[0].split("#", 1)[0]
    if os.path.isabs(text) and os.path.isfile(text):
        return os.path.realpath(text)
    rel = text.replace("\\", "/").lstrip("/")
    for base in base_dirs:
        if not base:
            continue
        candidate = os.path.join(base, rel)
        if os.path.isfile(candidate):
            return os.path.realpath(candidate)
        # Common asset-list files store paths relative to Progress/Images even when the list is nested.
        if "/shadowbox/" in rel:
            tail = rel[rel.index("shadowbox/"):]
            candidate = os.path.join(base, tail)
            if os.path.isfile(candidate):
                return os.path.realpath(candidate)
    return ""


def _read_generated_asset_records_from_payload(payload, source_path, progress_root):
    records = []
    if not isinstance(payload, dict):
        return records
    for key in ("assets", "asset_list", "assetList", "panorama_assets", "shadowbox_panorama_assets"):
        value = payload.get(key)
        if isinstance(value, list):
            records.extend([item for item in value if isinstance(item, dict)])
    # Include well-known manifest members referenced by name.
    scalar_roles = {
        "panorama_asset_list": "workflowManifest",
        "shadowbox_panorama_asset_list_json": "workflowManifest",
        "manifest_path": "shadowboxManifest",
        "panorama_ios_handoff_manifest": "panoramaManifest",
        "panorama_background": "panoramaBackground",
        "panorama_background_jpg": "panoramaBackground",
        "shadowbox_panorama_background_jpg": "panoramaBackground",
        "panorama_generator_config_used": "panoramaGeneratorConfig",
        "shadowbox_panorama_generator_config_json": "panoramaGeneratorConfig",
    }
    for key, role in scalar_roles.items():
        if payload.get(key):
            records.append({"path": payload.get(key), "role": role})
    for key in ("panorama_depth", "shadowbox_panorama_depth"):
        value = payload.get(key)
        if isinstance(value, dict):
            for subkey, subvalue in value.items():
                if subvalue:
                    records.append({"path": subvalue, "role": str(subkey)})
    # Include the list/manifest file itself.
    if source_path and os.path.isfile(source_path):
        records.append({"path": source_path, "role": "workflowManifest"})
    return records


def _collect_generated_asset_records_for_card(card_json, card_jpeg_path):
    progress_root = _generated_asset_progress_root_from_card_path(card_jpeg_path)
    list_paths = _generated_asset_list_candidates(card_json, card_jpeg_path)
    records = []
    seen_lists = set()
    for list_path in list_paths:
        abs_list = _resolve_generated_asset_path(list_path, [progress_root, os.path.dirname(list_path) if os.path.isabs(list_path) else ""])
        if not abs_list or abs_list in seen_lists:
            continue
        seen_lists.add(abs_list)
        try:
            with open(abs_list, "r", encoding="utf-8") as f:
                payload = json.load(f)
            records.extend(_read_generated_asset_records_from_payload(payload, abs_list, progress_root))
        except Exception as e:
            print_log(f"writeEXIF generated asset-list read failed {abs_list} {e!r}")
    return records, progress_root



def _kind_for_embedded_asset(mime, path_value):
    mime = str(mime or "")
    lower = str(path_value or "").lower()
    if mime.startswith("image/"):
        return "image"
    if mime == "application/json" or lower.endswith(".json"):
        return "json"
    if lower.endswith(".usdz") or mime in ("model/vnd.usdz+zip", "model/usd"):
        return "model"
    return "file"


def _build_asset_list_blobs_from_generated_zip(zip_path, package_manifest):
    """Expand generated_assets.zip into normal embedded package JSON blobs.

    Older generated-asset packing appended one raw ZIP block plus a
    generated_asset_package_manifest JSON blob. Native readers then saw one large
    opaque payload and could not route individual PNG/JSON/USDZ/.mcworld members.

    This emits the same card-package shape used by template ZIP packing:
      - asset_list: one dataUrl entry per ZIP member
      - package_manifest: roles/entrypoints for those individual entries

    Swift/AR can then materialize each member as a normal file. Images/USDZ go to
    AR, while .mcworld can be detected and sent to Share.
    """
    if not zip_path or not os.path.exists(zip_path):
        return []

    package_manifest = package_manifest if isinstance(package_manifest, dict) else {}
    manifest_assets = package_manifest.get("assets") if isinstance(package_manifest.get("assets"), list) else []
    manifest_by_path = {}
    for asset in manifest_assets:
        if not isinstance(asset, dict):
            continue
        key = str(asset.get("path") or "").replace("\\", "/").lstrip("/")
        if key:
            manifest_by_path[key] = asset

    asset_list = []
    roles = {}
    total_size = 0
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            for name in z.namelist():
                if not name or name.endswith("/"):
                    continue
                safe_name = _safe_payload_relpath(name)
                if not safe_name:
                    continue
                with z.open(name, "r") as f:
                    data = f.read()
                mime, _ = mimetypes.guess_type(safe_name)
                if not mime:
                    source_meta = manifest_by_path.get(safe_name, {})
                    mime = str(source_meta.get("mime") or "application/octet-stream")
                source_meta = manifest_by_path.get(safe_name, {})
                role = str(source_meta.get("role") or _guess_generated_asset_role(safe_name, mime) or _guess_asset_role(safe_name, mime))
                entry = {
                    "id": safe_name,
                    "key": safe_name,
                    "path": safe_name,
                    "name": os.path.basename(safe_name),
                    "mime": mime,
                    "kind": _kind_for_embedded_asset(mime, safe_name),
                    "role": role,
                    "type": _kind_for_embedded_asset(mime, safe_name),
                    "encoding": "data-url",
                    "size": len(data),
                    "dataUrl": _file_bytes_to_data_url(safe_name, data),
                    "metadata": {
                        "source": "generated_assets",
                        "original_path": safe_name,
                    }
                }
                # Preserve useful manifest metadata without copying source_path.
                for meta_key in ("description", "required", "world", "dimension", "sourceName"):
                    if meta_key in source_meta:
                        entry["metadata"][meta_key] = source_meta.get(meta_key)
                asset_list.append(entry)
                roles.setdefault(role or "resource", []).append(safe_name)
                total_size += len(data)
    except Exception as e:
        print_log(f"writeEXIF generated asset zip expand failed {e!r}")
        return []

    if not asset_list:
        return []

    expanded_manifest = dict(package_manifest)
    expanded_manifest["format"] = "cinterforge.generated_asset_package"
    expanded_manifest["version"] = str(expanded_manifest.get("version") or "1.0")
    expanded_manifest["encoding"] = "data-url-asset-list"
    expanded_manifest["package_file"] = "embedded"
    expanded_manifest["asset_count"] = len(asset_list)
    expanded_manifest["total_asset_bytes"] = total_size
    expanded_manifest["assets"] = [
        {k: v for k, v in item.items() if k not in ("dataUrl", "metadata")}
        for item in asset_list
    ]
    expanded_manifest["roles"] = roles
    # Remove raw ZIP payload fields so readers do not look for an opaque block.
    for key in ("payload_entry_name", "payload_entry_kind", "payload_entry_index"):
        expanded_manifest.pop(key, None)

    return [
        _json_blob_envelope_bytes("asset_list", asset_list),
        _json_blob_envelope_bytes("package_manifest", expanded_manifest),
    ]

def _build_generated_asset_package_zip(card_json, card_jpeg_path):
    records, progress_root = _collect_generated_asset_records_for_card(card_json, card_jpeg_path)
    if not records:
        return "", {}, 0, []
    base_dirs = []
    if progress_root:
        base_dirs.append(progress_root)
    for candidate in _generated_asset_list_candidates(card_json, card_jpeg_path):
        if os.path.isabs(str(candidate or "")):
            base_dirs.append(os.path.dirname(candidate))
    seen = set()
    assets = []
    for record in records:
        if not isinstance(record, dict):
            continue
        source = (record.get("absolute_path") or record.get("absolutePath") or record.get("local_path") or
                  record.get("localPath") or record.get("file_path") or record.get("filePath") or
                  record.get("path") or record.get("src") or record.get("url") or "")
        abs_path = _resolve_generated_asset_path(source, base_dirs)
        if not abs_path or abs_path in seen:
            continue
        seen.add(abs_path)
        rel = (record.get("payload_path") or record.get("payloadPath") or record.get("relative_path") or
               record.get("relativePath") or record.get("package_path") or record.get("packagePath") or
               record.get("path") or "")
        if os.path.isabs(str(rel)) or str(rel).startswith("file:"):
            try:
                rel = os.path.relpath(abs_path, progress_root) if progress_root else os.path.basename(abs_path)
            except Exception:
                rel = os.path.basename(abs_path)
        rel = _safe_payload_relpath(rel) or os.path.basename(abs_path)
        mime, _ = mimetypes.guess_type(rel)
        if not mime:
            mime = str(record.get("mime") or record.get("content_type") or record.get("contentType") or "application/octet-stream")
        role = str(record.get("role") or record.get("asset_role") or record.get("assetRole") or _guess_generated_asset_role(rel, mime))
        try:
            size = os.path.getsize(abs_path)
        except Exception:
            size = 0
        assets.append({
            "path": rel,
            "name": os.path.basename(rel),
            "role": role,
            "mime": mime,
            "required": bool(record.get("required", True)),
            "size": size,
            "description": str(record.get("description") or record.get("debug_label") or record.get("label") or role),
            "source_path": abs_path,
        })
    if not assets:
        return "", {}, 0, []
    import tempfile
    fd, zip_path = tempfile.mkstemp(prefix="cinter_generated_assets_", suffix=".zip")
    os.close(fd)
    manifest_assets = []
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            consumed_source_paths = []
            for asset in assets:
                source_path = asset.pop("source_path")
                z.write(source_path, asset["path"])
                consumed_source_paths.append(source_path)
                manifest_assets.append(dict(asset))
            package_manifest = {
                "format": "cinterforge.generated_asset_package",
                "version": "1.0",
                "assets": manifest_assets,
                "roles": {},
            }
            for asset in manifest_assets:
                package_manifest["roles"].setdefault(asset.get("role") or "resource", []).append(asset.get("path"))
            z.writestr("manifest.json", json.dumps(package_manifest, ensure_ascii=False, indent=2))
        package_manifest["package_file"] = "generated_assets.zip"
        package_manifest["asset_count"] = len(manifest_assets)
        package_manifest["encoding"] = "zip-appended-payload"
        return zip_path, package_manifest, len(manifest_assets), consumed_source_paths
    except Exception as e:
        print_log(f"writeEXIF generated asset package build failed {e!r}")
        try:
            os.remove(zip_path)
        except Exception:
            pass
        return "", {}, 0, []


def _delete_consumed_generated_asset_files(consumed_paths):
    """Delete only the exact generated runtime files that were packed into the card.

    This prevents stale pano/shadowbox Progress/Images assets from being packed
    into later normal SD cards.  It intentionally does not remove folders and it
    only touches paths under the CinterForge Progress directory.
    """
    try:
        progress_root = os.path.realpath(os.path.join(os.path.expanduser("~/Library/Application Support/CinterForge"), "Progress"))
    except Exception:
        progress_root = ""
    removed = 0
    for raw_path in consumed_paths or []:
        try:
            path = os.path.realpath(str(raw_path or ""))
            if not path or not os.path.isfile(path):
                continue
            if progress_root and not (path == progress_root or path.startswith(progress_root + os.sep)):
                print_log(f"writeEXIF skip generated asset cleanup outside Progress {path}")
                continue
            os.remove(path)
            removed += 1
        except Exception as e:
            print_log(f"writeEXIF generated asset cleanup failed {raw_path} {e!r}")
    if removed:
        print_log(f"writeEXIF generated asset cleanup removed={removed}")


def _load_card_alternate_payload(path):
    """Read a card's optional image or arbitrary source file exactly once.

    Story runtimes (.z3/.z8/.zblorb), documents and other non-image payloads
    are binary data, not images. Only image MIME types are passed to Pillow;
    all other files are embedded byte-for-byte for the v3 card manifest.
    """
    if not path or not os.path.isfile(path):
        return None

    mime, _ = mimetypes.guess_type(str(path))
    if mime and mime.startswith("image/"):
        try:
            with Image.open(path) as source_image:
                jpeg, _ = compress_jpeg(source_image.convert("RGB"))
            print_log(f"writeEXIF image {path} loaded")
            return jpeg
        except Exception as error:
            # Keep the previous raw-file fallback when the filename looks like
            # an image but the supplied payload cannot be decoded as one.
            print_log(f"writeEXIF image conversion failed {path} {error!r}; embedding raw bytes")

    with open(path, "rb") as payload_file:
        payload = payload_file.read()
    print_log(f"writeEXIF raw payload {path} loaded")
    return payload


def writeEXIF(card_jpeg_path, json_string, artwork_path, alt_data_path):
    import os, io
    import piexif
    from PIL import Image

    card_json = None
    extra_json_blob_specs = []
    try:
        card_json = json.loads(json_string)
        if isinstance(card_json, dict):
            raw_extra_json_blobs = card_json.pop("__extra_json_blobs", None)
            card_json.pop("asset_manifest", None)
            if raw_extra_json_blobs:
                if isinstance(raw_extra_json_blobs, str):
                    try:
                        raw_extra_json_blobs = json.loads(raw_extra_json_blobs)
                    except Exception:
                        raw_extra_json_blobs = []
                if isinstance(raw_extra_json_blobs, list):
                    extra_json_blob_specs = raw_extra_json_blobs
            json_string = json.dumps(card_json, ensure_ascii=False)
    except Exception:
        card_json = None

    # Build JSON BYTES (not char length)
    # print_log(f"writeEXIF {json_string}")
    json_bytes = json_string.encode("utf-8")

    # ---- build thumbnails (your code) ----
    sizes = []
    data_size = 0

    image = Image.open(card_jpeg_path).convert('RGB')
    # print_log(f"writeEXIF {card_jpeg_path} loaded")

    artwork = None
    if artwork_path and os.path.exists(artwork_path):
        artwork = Image.open(artwork_path).convert('RGB')
        print_log(f"writeEXIF {artwork_path} loaded")
    else:
        # Artwork is optional. Character/skin cards intentionally carry the
        # rendered card face, card thumbnails, and skin assets, but no bundled
        # art_original or artwork thumbnails.
        print_log("writeEXIF no artwork supplied; omitting artwork payload slots")


    magic = "04200420"
    version = 2

    art_w = artwork.width if artwork else 0
    art_h = artwork.height if artwork else 0

    # Header has:
    # magic(8 bytes) + header_size(4) + version(4) + art_w(4) + art_h(4)  => 24 bytes after magic
    # "header_size" field is computed as 8*num_header_items;  set num_header_items = 1 then +2
    num_header_items = 1
    num_header_items += 2
    header_size = 8 * num_header_items  

    # first entry is json_string size
    sizes.append(len(json_bytes))

    # thumbs
    small_thumb, small_thumb_size = compress_jpeg(image.resize((round(image.width/8), round(image.height/8)), Image.Resampling.BICUBIC))
    sizes.append(small_thumb_size)

    artwork_small_thumb = b""
    artwork_med_thumb = b""
    artwork_lg_thumb = b""
    artwork_jpeg = b""
    if artwork:
        artwork_small_thumb, artwork_small_thumb_size = compress_jpeg(artwork.resize((round(artwork.width/8), round(artwork.height/8)), Image.Resampling.BICUBIC))
        sizes.append(artwork_small_thumb_size)

    med_thumb, med_thumb_size = compress_jpeg(image.resize((round(image.width/4), round(image.height/4)), Image.Resampling.BICUBIC))
    sizes.append(med_thumb_size)

    if artwork:
        artwork_med_thumb, artwork_med_thumb_size = compress_jpeg(artwork.resize((round(artwork.width/4), round(artwork.height/4)), Image.Resampling.BICUBIC))
        sizes.append(artwork_med_thumb_size)

    lg_thumb, lg_thumb_size = compress_jpeg(image.resize((round(image.width/2), round(image.height/2)), Image.Resampling.BICUBIC))
    sizes.append(lg_thumb_size)

    if artwork:
        artwork_lg_thumb, artwork_lg_thumb_size = compress_jpeg(artwork.resize((round(artwork.width/2), round(artwork.height/2)), Image.Resampling.BICUBIC))
        sizes.append(artwork_lg_thumb_size)

        artwork_jpeg, artwork_jpeg_size = compress_jpeg(artwork)
        sizes.append(artwork_jpeg_size)

    alt_data = None
    alt_data_size = 0
    generated_asset_package_path = ""
    generated_asset_package_size = 0
    generated_asset_package_manifest = {}
    generated_asset_package_count = 0
    generated_asset_consumed_paths = []
    extra_blob_payloads = []
    try:
        generated_asset_package_path, generated_asset_package_manifest, generated_asset_package_count, generated_asset_consumed_paths = _build_generated_asset_package_zip(card_json, card_jpeg_path)
        if generated_asset_package_path and os.path.exists(generated_asset_package_path):
            generated_asset_package_size = os.path.getsize(generated_asset_package_path)
            print_log(f"writeEXIF backend generated asset package {generated_asset_package_count} assets, bytes={generated_asset_package_size}")

            # Expand the generated ZIP into individual embedded dataUrl assets.
            # Do not append the ZIP itself as an opaque payload block; native/AR
            # needs separate PNG/JSON/USDZ/.mcworld entries.
            expanded_asset_blobs = _build_asset_list_blobs_from_generated_zip(
                generated_asset_package_path,
                generated_asset_package_manifest
            )
            if expanded_asset_blobs:
                extra_blob_payloads.extend(expanded_asset_blobs)
                for expanded_blob in expanded_asset_blobs:
                    sizes.append(len(expanded_blob))
                generated_asset_package_manifest = {}
            else:
                print_log("writeEXIF generated asset package expansion produced no embedded assets")
    except Exception as e:
        print_log(f"writeEXIF generated asset package failed {e!r}")

    if extra_json_blob_specs:
        for blob_spec in extra_json_blob_specs:
            try:
                if not isinstance(blob_spec, dict):
                    continue
                blob_name = str(blob_spec.get("name") or "")
                if not blob_name:
                    continue
                extra_blob = _json_blob_envelope_bytes(blob_name, blob_spec.get("data"))
                extra_blob_payloads.append(extra_blob)
                sizes.append(len(extra_blob))
            except Exception as e:
                print_log(f"writeEXIF inline extra blob failed {e!r}")
    
    if generated_asset_package_manifest:
        try:
            extra_blob_payloads.append(_json_blob_envelope_bytes("generated_asset_package_manifest", generated_asset_package_manifest))
            sizes.append(len(extra_blob_payloads[-1]))
        except Exception as e:
            print_log(f"writeEXIF generated asset manifest blob failed {e!r}")

    #This can be a path to an image - for image to image
    # It can also be a path to a zip file containing "template stuff"

    # Template-card path: unpack zip contents into explicit appended JSON blobs.
    if alt_data_path and str(alt_data_path).lower().endswith(".zip") and os.path.exists(alt_data_path):
        try:
            template_blobs = _build_embedded_template_blobs(alt_data_path, card_json)
            extra_blob_payloads.extend(template_blobs)
            for extra_blob in template_blobs:
                sizes.append(len(extra_blob))
            print_log(f"writeEXIF embedded template zip {alt_data_path} -> {len(extra_blob_payloads)} blobs")
        except Exception as e:
            print_log(f"writeEXIF embed zip failed {alt_data_path} {e!r}")

    # A runtime/story source is a raw payload, not a card image. When a
    # template ZIP has already been expanded into explicit manifest blocks,
    # do not embed that ZIP a second time.
    if alt_data_path and not extra_blob_payloads:
        alt_data = _load_card_alternate_payload(alt_data_path)
        if alt_data:
            alt_data_size = len(alt_data)
            sizes.append(alt_data_size)


    # offsets / payload body
    # Version 3 payloads are manifest-driven: after the metadata JSON there is
    # exactly one asset list block that describes every following binary/json
    # block. Legacy readers stay on the version 1/2 parser; new readers use this
    # manifest and do not depend on hard-coded artwork/card-thumbnail slots.
    version = 3

    def _v3_asset_kind(mime_value, path_value):
        try:
            return _kind_for_embedded_asset(mime_value, path_value)
        except Exception:
            mime_text = str(mime_value or "")
            if mime_text.startswith("image/"):
                return "image"
            if mime_text == "application/json" or str(path_value or "").lower().endswith(".json"):
                return "json"
            return "file"

    def _decode_data_url_bytes(data_url):
        text = str(data_url or "")
        if not text.startswith("data:") or "," not in text:
            return None, ""
        header, b64 = text.split(",", 1)
        mime = header[5:].split(";", 1)[0] or "application/octet-stream"
        try:
            return base64.b64decode(b64), mime
        except Exception:
            return None, mime

    payload_blocks = [json_bytes]
    v3_assets = []

    def _add_v3_asset(asset_type, role, name, mime, data, extra=None):
        if not data:
            return
        path_value = str(name or f"asset_{len(v3_assets):03d}")
        block_index = len(payload_blocks)
        entry = {
            "id": path_value,
            "key": path_value,
            "path": path_value,
            "name": os.path.basename(path_value) or path_value,
            "type": str(asset_type or _v3_asset_kind(mime, path_value)),
            "kind": _v3_asset_kind(mime, path_value),
            "role": str(role or asset_type or "asset"),
            "mime": str(mime or "application/octet-stream"),
            "encoding": "payload-block",
            "block": block_index,
            "size": len(data),
        }
        if extra and isinstance(extra, dict):
            for k, v in extra.items():
                if v is not None and v != "":
                    entry[k] = v
        v3_assets.append(entry)
        payload_blocks.append(data)

    _add_v3_asset("card_thumbnail", "cardThumbSmall", "card/thumb_sm.jpg", "image/jpeg", small_thumb)
    _add_v3_asset("card_thumbnail", "cardThumbMedium", "card/thumb_m.jpg", "image/jpeg", med_thumb)
    _add_v3_asset("card_thumbnail", "cardThumbLarge", "card/thumb_lg.jpg", "image/jpeg", lg_thumb)

    if artwork:
        _add_v3_asset("artwork_thumbnail", "artThumbSmall", "artwork/thumb_sm.jpg", "image/jpeg", artwork_small_thumb)
        _add_v3_asset("artwork_thumbnail", "artThumbMedium", "artwork/thumb_m.jpg", "image/jpeg", artwork_med_thumb)
        _add_v3_asset("artwork_thumbnail", "artThumbLarge", "artwork/thumb_lg.jpg", "image/jpeg", artwork_lg_thumb)
        _add_v3_asset("artwork_original", "artworkOriginal", "artwork/original.jpg", "image/jpeg", artwork_jpeg, {"width": art_w, "height": art_h})

    if alt_data and alt_data_size > 0:
        alt_name = os.path.basename(str(alt_data_path or "source_image")) or "source_image"
        mime, _ = mimetypes.guess_type(alt_name)
        if not mime:
            mime = "application/octet-stream"
        _add_v3_asset("source_image", "sourceImage", alt_name, mime, alt_data)

    for extra_blob in extra_blob_payloads:
        try:
            parsed = json.loads(extra_blob.decode("utf-8"))
        except Exception:
            parsed = None

        if isinstance(parsed, dict) and parsed.get("__cinter_json_blob__") is True:
            blob_name = str(parsed.get("name") or "json_blob")
            blob_data = parsed.get("data")
            if blob_name in ("asset_list", "assetList", "assets") and isinstance(blob_data, list):
                for idx, item in enumerate(blob_data):
                    if not isinstance(item, dict):
                        continue
                    raw, mime = _decode_data_url_bytes(item.get("dataUrl") or item.get("dataURL") or item.get("url") or item.get("src"))
                    if raw is None:
                        continue
                    path_value = str(item.get("path") or item.get("id") or item.get("key") or item.get("name") or f"asset_{idx:03d}")
                    entry_extra = {
                        "id": str(item.get("id") or path_value),
                        "key": str(item.get("key") or path_value),
                        "display_name": item.get("display_name") or item.get("displayName"),
                        "skin_hash": item.get("skin_hash") or item.get("skinHash"),
                        "is_current": item.get("is_current") if "is_current" in item else item.get("isCurrent"),
                        "metadata": item.get("metadata") if isinstance(item.get("metadata"), dict) else None,
                    }
                    _add_v3_asset(
                        str(item.get("type") or item.get("kind") or _v3_asset_kind(mime, path_value)),
                        str(item.get("role") or _guess_asset_role(path_value, mime)),
                        path_value,
                        str(item.get("mime") or mime),
                        raw,
                        entry_extra
                    )
                continue

            # Keep named JSON blobs as normal listed assets instead of out-of-band
            # payload slots.  This preserves template/package manifests while
            # keeping v3 to one asset list.
            json_asset_bytes = json.dumps(blob_data, ensure_ascii=False).encode("utf-8")
            _add_v3_asset("json_blob", blob_name, f"json/{blob_name}.json", "application/json", json_asset_bytes)
        else:
            _add_v3_asset("json_blob", "jsonBlob", f"json/blob_{len(v3_assets):03d}.json", "application/json", extra_blob)

    asset_manifest = {
        "format": "cinterforge.payload.assets",
        "version": 3,
        "encoding": "payload-blocks",
        "assets": v3_assets,
    }
    payload_blocks.insert(1, json.dumps(asset_manifest, ensure_ascii=False).encode("utf-8"))

    # Inserting the manifest at block 1 shifts every already-recorded asset block
    # index by one.
    for asset in v3_assets:
        try:
            asset["block"] = int(asset.get("block") or 0) + 1
        except Exception:
            pass
    payload_blocks[1] = json.dumps(asset_manifest, ensure_ascii=False).encode("utf-8")

    offset_count = len(payload_blocks) + 1
    offset_table_size = offset_count * 8
    header_size = 8 + 4 + 4 + 4 + 4 + 4
    offset = header_size + offset_table_size
    offsets = [offset]
    for block in payload_blocks:
        offset += len(block)
        offsets.append(offset)

    payload = io.BytesIO()
    payload.write(magic.encode('utf-8'))
    payload.write(header_size.to_bytes(4, 'little'))
    payload.write(version.to_bytes(4, 'little'))
    payload.write(art_w.to_bytes(4, 'little'))
    payload.write(art_h.to_bytes(4, 'little'))
    payload.write(offset_table_size.to_bytes(4, 'little'))
    for off in offsets:
        payload.write(off.to_bytes(8, 'little'))
    for block in payload_blocks:
        payload.write(block)

    payload_bytes = payload.getvalue()

    # ----------------------------
    # CRITICAL: write JPEG to memory first so we can embed the correct offset
    # JS expects: "AI Control Data: <number>"
    # ----------------------------

    # The frontend/browser is the card renderer.  Preserve the rendered JPEG
    # face exactly and only patch the EXIF UserComment offset before appending
    # the backend-generated payload.  Do not re-render/re-save the card face
    # through Pillow here.

    # Use fixed-width digits so the comment length stays constant.
    # (Digits value doesn't affect file size if length is fixed.)
    DIGITS = 16
    placeholder_comment = f"AI Control Data: {'0'*DIGITS}"

    # Pass 1: get size with placeholder EXIF.
    jpeg1 = _jpeg_bytes_with_user_comment_preserve_pixels(card_jpeg_path, placeholder_comment)
    offset_start = len(jpeg1)

    # Pass 2: embed the real offset, padded to the same width.
    final_comment = f"AI Control Data: {offset_start:0{DIGITS}d}"
    jpeg2 = _jpeg_bytes_with_user_comment_preserve_pixels(card_jpeg_path, final_comment)

    # Sanity: size should match because the comment width is fixed.
    if len(jpeg2) != offset_start:
        print_log(f"WARNING: JPEG size changed between passes {offset_start} -> {len(jpeg2)}")
        offset_start = len(jpeg2)
        final_comment = f"AI Control Data: {offset_start:0{DIGITS}d}"
        jpeg2 = _jpeg_bytes_with_user_comment_preserve_pixels(card_jpeg_path, final_comment)

    # Write the preserved rendered JPEG bytes once, then append payload.
    with open(card_jpeg_path, "wb") as f:
        f.write(jpeg2)
        f.flush()

    with open(card_jpeg_path, "ab") as f:
        f.write(payload_bytes)

    print_log(f"Stored in EXIF: {get_exif_user_comment(card_jpeg_path)}")
    print_log(f"Payload appended at offset {offset_start}, bytes={len(payload_bytes)}")
    if generated_asset_package_path:
        try:
            os.remove(generated_asset_package_path)
        except Exception:
            pass
    _delete_consumed_generated_asset_files(generated_asset_consumed_paths)
    

def get_exif_user_comment(image_path):
    import struct, piexif
    try:
        img = Image.open(image_path)
        if "exif" not in img.info:
            return None
        exif_dict = piexif.load(img.info["exif"])
        b = exif_dict["Exif"].get(piexif.ExifIFD.UserComment)
        if not b:
            return None
        return b.decode('utf-8', errors='replace')
    except Exception as e:
        print_log(f"Error loading EXIF comment: {e!r}")
        return None


# --- Embedded card parsing cache ---
_embedded_card_cache = {}
_embedded_card_cache_lock = __import__('threading').Lock()
# Limits: max entries and max total bytes
_EMBED_CACHE_MAX_ENTRIES = 64
_EMBED_CACHE_MAX_BYTES = 50 * 1024 * 1024  # 50 MB


def _read_embedded_payload_blocks_from_card(card_jpeg_path):
    """Return decoded payload blocks from a CinterForge card JPEG.

    The payload offset is stored in the EXIF UserComment.  This helper is used
    by both the legacy JSON-blob reader and the v3 manifest reader so callers do
    not need to know whether a card was written by the old data-url blob packer
    or the newer payload-block asset manifest packer.
    """
    blocks = []
    payload_version = 0
    try:
        comment = get_exif_user_comment(card_jpeg_path)
        if not comment:
            return blocks, payload_version
        parts = str(comment).split(":")
        if len(parts) < 2:
            return blocks, payload_version
        try:
            offset = int(parts[-1].strip())
        except Exception:
            return blocks, payload_version

        with open(card_jpeg_path, 'rb') as f:
            f.seek(offset)
            magic = f.read(8)
            if len(magic) < 8 or magic != b"04200420":
                return blocks, payload_version
            header_size_bytes = f.read(4)
            if len(header_size_bytes) < 4:
                return blocks, payload_version
            _header_size = int.from_bytes(header_size_bytes, 'little')
            payload_version = int.from_bytes(f.read(4), 'little')
            _art_w = int.from_bytes(f.read(4), 'little')
            _art_h = int.from_bytes(f.read(4), 'little')
            offset_table_size = int.from_bytes(f.read(4), 'little')

            offsets = []
            for _ in range(max(0, offset_table_size // 8)):
                off_bytes = f.read(8)
                if len(off_bytes) < 8:
                    break
                offsets.append(int.from_bytes(off_bytes, 'little'))

            for i in range(len(offsets) - 1):
                start = offsets[i]
                end = offsets[i + 1]
                size = end - start
                if size <= 0:
                    continue
                f.seek(offset + start)
                blocks.append(f.read(size))
    except Exception as e:
        print_log(f"_read_embedded_payload_blocks_from_card failed: {e}")
    return blocks, payload_version


def _decode_embedded_json_block(block):
    try:
        return json.loads(block.decode('utf-8'))
    except Exception:
        return None


def _asset_matches_request(asset_path, asset_request_path):
    path = str(asset_path or '').replace('\\', '/')
    request = str(asset_request_path or '').replace('\\', '/').lstrip('/')
    if not path or not request:
        return False
    return path == request or path.endswith('/' + request) or path.endswith(request)


def _v3_asset_manifest_from_blocks(blocks):
    for block in blocks:
        parsed = _decode_embedded_json_block(block)
        if isinstance(parsed, dict) and parsed.get('format') == 'cinterforge.payload.assets':
            return parsed
    return None


def _v3_embedded_asset_from_blocks(blocks, asset_request_path):
    manifest = _v3_asset_manifest_from_blocks(blocks)
    if not isinstance(manifest, dict):
        return None
    assets = manifest.get('assets') if isinstance(manifest.get('assets'), list) else []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if not _asset_matches_request(asset.get('path') or asset.get('id') or asset.get('key'), asset_request_path):
            continue
        try:
            block_index = int(asset.get('block'))
        except Exception:
            continue
        if block_index < 0 or block_index >= len(blocks):
            continue
        return (blocks[block_index], str(asset.get('mime') or 'application/octet-stream'))
    return None


def _parse_embedded_json_blobs_from_card(card_jpeg_path):
    """Read embedded JSON blobs from a card JPEG payload.

    Older cards stored named ``__cinter_json_blob__`` entries such as card_json,
    template_json, asset_list, and package_manifest.  New v3 cards store one
    asset manifest plus individual payload blocks.  Expose both shapes through
    the same dictionary so existing template/RAG/model readers continue to work.
    """
    blobs = {}
    try:
        blocks, _payload_version = _read_embedded_payload_blocks_from_card(card_jpeg_path)
        if not blocks:
            return blobs

        # Legacy named JSON-blob envelopes.
        for block in blocks:
            parsed = _decode_embedded_json_block(block)
            if isinstance(parsed, dict) and parsed.get('__cinter_json_blob__'):
                blobs[parsed.get('name')] = parsed.get('data')

        # v3 payload-block asset manifest.  Readers still expect asset_list and
        # common named JSON blobs, so synthesize those from the v3 manifest.
        manifest = _v3_asset_manifest_from_blocks(blocks)
        if isinstance(manifest, dict):
            assets = manifest.get('assets') if isinstance(manifest.get('assets'), list) else []
            blobs.setdefault('asset_manifest', manifest)
            blobs.setdefault('asset_list', assets)
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                path = str(asset.get('path') or asset.get('id') or asset.get('key') or '')
                role = str(asset.get('role') or '')
                mime = str(asset.get('mime') or '')
                if mime != 'application/json' and not path.lower().endswith('.json'):
                    continue
                try:
                    block_index = int(asset.get('block'))
                except Exception:
                    continue
                if block_index < 0 or block_index >= len(blocks):
                    continue
                parsed = _decode_embedded_json_block(blocks[block_index])
                if parsed is None:
                    continue
                basename = os.path.basename(path).lower()
                if role in ('card_json', 'template_json', 'package_manifest'):
                    blobs.setdefault(role, parsed)
                if basename == 'card_json.json':
                    blobs.setdefault('card_json', parsed)
                elif basename == 'template_json.json':
                    blobs.setdefault('template_json', parsed)
                elif basename == 'package_manifest.json':
                    blobs.setdefault('package_manifest', parsed)
    except Exception as e:
        print_log(f"_parse_embedded_json_blobs_from_card failed: {e}")
    return blobs


def get_cached_embedded_json_blobs(card_jpeg_path):
    """Return parsed embedded JSON blobs for card_jpeg_path using an LRU cache.

    If underlying file mtime changed, re-parse. Returns a dict of blobs.
    """
    try:
        card_path = str(card_jpeg_path)
        if not card_path:
            return {}
        try:
            mtime = os.path.getmtime(card_path)
        except Exception:
            mtime = None

        with _embedded_card_cache_lock:
            entry = _embedded_card_cache.get(card_path)
            if entry and entry.get('mtime') == mtime:
                entry['last_access'] = time.time()
                return entry.get('blobs') or {}

        # parse fresh
        blobs = _parse_embedded_json_blobs_from_card(card_path)
        # estimate weight
        try:
            weight = 0
            for k, v in (blobs.items() if isinstance(blobs, dict) else []):
                weight += len(str(v))
        except Exception:
            weight = 0

        with _embedded_card_cache_lock:
            _embedded_card_cache[card_path] = {'blobs': blobs, 'mtime': mtime, 'last_access': time.time(), 'weight': weight}

            # Evict if over limits
            total_bytes = sum(e.get('weight', 0) for e in _embedded_card_cache.values())
            while (len(_embedded_card_cache) > _EMBED_CACHE_MAX_ENTRIES) or (total_bytes > _EMBED_CACHE_MAX_BYTES):
                # evict least-recently-used
                oldest_key = None
                oldest_access = time.time()
                for k, v in _embedded_card_cache.items():
                    if v.get('last_access', 0) < oldest_access:
                        oldest_access = v.get('last_access', 0)
                        oldest_key = k
                if oldest_key is None:
                    break
                removed = _embedded_card_cache.pop(oldest_key, None)
                if removed:
                    total_bytes -= removed.get('weight', 0)
        return blobs
    except Exception as e:
        print_log(f"get_cached_embedded_json_blobs failed: {e}")
        return {}


def get_embedded_asset_from_card(card_jpeg_path, asset_request_path):
    """Return (bytes, mime) for an embedded card asset path.

    Supports both legacy data-url asset_list payloads and the current v3
    payload-block asset manifest.  This is the central accessor used by Cinter
    RAG, model manifests, template plugin loading, and HTTP asset serving.
    """
    try:
        blocks, _payload_version = _read_embedded_payload_blocks_from_card(card_jpeg_path)
        if blocks:
            v3_result = _v3_embedded_asset_from_blocks(blocks, asset_request_path)
            if v3_result:
                return v3_result

        # Legacy fallback: named asset_list JSON blob containing data URLs.
        blobs = get_cached_embedded_json_blobs(card_jpeg_path)
        asset_list = blobs.get('asset_list') or []
        if not isinstance(asset_list, list):
            return None
        candidates = []
        for item in asset_list:
            if not isinstance(item, dict):
                continue
            path = str(item.get('path') or '')
            if _asset_matches_request(path, asset_request_path):
                candidates.append(item)
        if not candidates:
            return None
        chosen = candidates[0]
        data_url = chosen.get('dataUrl')
        if not data_url or not str(data_url).startswith('data:'):
            return None
        try:
            header, b64 = str(data_url).split(',', 1)
            mime = header.split(';')[0][5:] or 'application/octet-stream'
            import base64 as _b64
            data_bytes = _b64.b64decode(b64)
            return (data_bytes, mime)
        except Exception as e:
            print_log(f"Failed to decode dataUrl for {asset_request_path}: {e}")
            return None
    except Exception as e:
        print_log(f"get_embedded_asset_from_card failed: {e}")
        return None


    import piexif
    from PIL import Image

    try:
        img = Image.open(image_path)
        if "exif" not in img.info:
            return None
        exif_dict = piexif.load(img.info["exif"])
        b = exif_dict["Exif"].get(piexif.ExifIFD.UserComment)
        if not b:
            return None
        return b.decode('utf-8', errors='replace')
    except Exception as e:
        print_log(f"Error loading EXIF comment: {e!r}")
        return None

# ---------------------------
# CLI
# ---------------------------

# def main():
#     parser = argparse.ArgumentParser(
#         description="Convert Tesseract dict-JSON to layered composite JSON"
#     )
#     parser.add_argument("--input", required=True, help="Path to Tesseract dictionary JSON file.")
#     parser.add_argument("--output", required=True, help="Path to write composite JSON.")
#     parser.add_argument("--background", required=True, help="Path to background image (bottom layer).")
#     parser.add_argument("--font", default="Helvetica", help="Font used for type layers (default: Helvetica).")
#     parser.add_argument("--block-color", default="#00FF00", help="Solid color for Block rectangles.")
#     parser.add_argument("--par-color", default="#0000FF", help="Solid color for Paragraph rectangles.")
#     parser.add_argument("--block-alpha", type=int, default=48, help="Opacity for Block rects (0-255).")
#     parser.add_argument("--par-alpha", type=int, default=40, help="Opacity for Paragraph rects (0-255).")
#     args = parser.parse_args()

#     convert_tesseract_to_layers(
#         input_path=args.input,
#         output_path=args.output,
#         background_path=args.background,
#         font=args.font,
#         block_color=args.block_color,
#         par_color=args.par_color,
#         block_alpha=args.block_alpha,
#         par_alpha=args.par_alpha,
#     )


# if __name__ == "__main__":
#     main()


#python json_to_psd.py ~/CIIData/Registry/WIZCST/testparse/json_output/WIZCSTSCRYCN2ED\#001en.json ~/CIIData/Registry/WIZCST/testparse/json_output/WIZCSTSCRYCN2ED\#001en.psd.json -background ~/CIIData/RawImages/WIZCST/Full/1993/WIZCSTSCRYCN2ED\#001en.jpg
# python json_to_psd.py \
#   --input "~/CIIData/Registry/WIZCST/testparse/json_output/WIZCSTSCRYCN2ED#001en.json" \
#   --output "~/CIIData/Registry/WIZCST/testparse/json_output/WIZCSTSCRYCN2ED#001en.psd.json" \
#   --background "~/CIIData/RawImages/WIZCST/Full/1993/WIZCSTSCRYCN2ED#001en.jpg" \
#   --font "Helvetica"
