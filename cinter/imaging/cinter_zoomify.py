#!/usr/bin/python3

import shutil
import os, time
import os.path
from os.path import dirname, abspath
import math, json
from PIL import Image, ImageDraw
import struct
from cinter.io.CinterLog import print_log
    
import pytesseract

# URLs and paths     
# pip install requests-file
import requests
import urllib.request

#Excel
#pip install openpyxl 
from openpyxl import load_workbook
from openpyxl import Workbook
import csv

from PIL import Image
Image.MAX_IMAGE_PIXELS = 100000000000

import numpy as np
from scipy.spatial import KDTree

import random

global pub_size
pub_size = 6

class TileRect(object):
    pass
#Default data location - external hard drive
my_data_folder =  os.path.expanduser("~/CIIData/")

# External Drive
my_uci_folder = my_data_folder + "UCITiles"
my_registry_folder = my_data_folder + "Registry"
my_prep_folder = my_data_folder + "RegistryImages"
my_sheets_output_folder = my_data_folder + "RegistryXLSX"
my_raw_images_folder = my_data_folder + "RawImages"
my_raw_data_folder = my_data_folder + "RawData"
my_database_folder = my_data_folder + "Database"

# PFF Header
# 1-4          Unused (4)
# 5-8          Version (int) (106 was latest)
# 9-108        Unused (100)
# 109-112      Tile Size (int)
# 113-116      Unused (4)
# 117-120      Headers Size (int)
# 121-124      Unused (4)
# 125-128      Tile Count (int)
# 129-1052     Unused (924)
# 1053-1056    Image Width (int)
# 1057-1060    Image Height (int)



# Offset Table Begin = 1060 - should be after baseHeight
# Offset Table tile count * 8 bytes per offset

# Tiles - packed in order: First tile is top-left corner tile of base level, last tile is tip of pyramid


def WriteUnused(file, unused_size):
	original_data = b''
	unused_data = original_data + b'\x00' * unused_size
	file.write(unused_data)
	file.flush()

def WriteInteger(file, integer_value):
	num_bytes = 4  # To represent as a 32-bit integer
	byte_representation = integer_value.to_bytes(num_bytes, byteorder='big', signed = False)
	file.write(byte_representation)
	file.flush()

def WriteLong(file, integer_value):
	num_bytes = 8  # To represent as a 64-bit integer
	byte_representation = integer_value.to_bytes(num_bytes, byteorder='big', signed = False)
	file.write(byte_representation)
	file.flush()

# SaveMapRectToPNG(urlDecode(filePathStdString.c_str()), sourceRect, destSize, imageSize, dim, whichMap);
#This code exports the current map as a folder of Zoomify tiles.
def ExportTileAsImageFile(img, mosaic_image, tileName, exportFolder, sourceRect, destWidth, destHeight, baseWidth, baseHeight, is_base, clearCache):
	output_path = os.path.join(exportFolder,tileName + ".jpg")
	uci_output_path = output_path + ".uci"
	# pff_path = exportFolder + ".pff"
	message = "ExportTileAsImageFile: " + output_path 
	# 	message += "," + str(sourceRect.left)
	# 	message += "," + str(sourceRect.right)
	# 	message += "," + str(sourceRect.top)
	# 	message += "," + str(sourceRect.bottom)
	# 	message += "," + str(destWidth)
	# 	message += "," + str(destHeight)
	# 	message += "," + str(baseWidth)
	# 	message += "," + str(baseHeight)
	# 	message += "," + str(is_base)
	# 	message += "," + str(clearCache)

	original_width, original_height = img.size
	if is_base:
		x = round((float(sourceRect.left)*float(original_width)) / float(baseWidth))
		y = round((float(sourceRect.top)*float(original_height)) / float(baseHeight))
		r, g, b = img.getpixel((x,y))
		color_to_find = [int(r),int(g),int(b)]
		uci_string = find_color(img.colors, img.tree, img.numpy_colors, color_to_find)
		file_name = uci_string + ".jpg"
		uci_file_name = uci_string + ".zip"
		
		pubisher = uci_string[0:pub_size]
		year = file_name[pub_size:+4]

				
		uci_src_path = os.path.join(my_uci_folder, pubisher, year, uci_file_name)
		cropped_path = os.path.join(img.cropped_folder_path, year, file_name)
		shutil.copy(uci_src_path, uci_output_path)
		cropped_image = Image.open(cropped_path)
		resized_img = cropped_image.resize((destWidth, destHeight), Image.Resampling.BICUBIC)

		#base level - save out resized image
		
		# first zfy folder format
		resized_img.save(output_path)
	
# copy in the uci data

		# then pff
		# get current offset (i.e. current file size)
		# write into offset table
		# go back to end
		# append bytes

		paste_position = (x*destWidth, y*destHeight)
		mosaic_image.paste(resized_img, paste_position)
	else:
		left = sourceRect.left
		upper = sourceRect.top
		right = sourceRect.right
		lower = sourceRect.bottom
		mod_w = img.currentWidth % destWidth
		if img.x == img.numX -1 and mod_w != 0:
			destWidth = mod_w
			
		mod_h = img.currentHeight % destHeight
		if img.y == img.numY -1 and mod_h != 0:
			destHeight = mod_h
			
		if img.numX == 1 and img.numY == 1:
			cropped_image = img.resize((destWidth, destHeight), Image.Resampling.BICUBIC)
			cropped_image.save(output_path)
		else:
			crop_box = (left, upper, right, lower)
			print_log(f"crop box: {left}, {upper}, {right}, {lower}")	
			print_log(f"dest: {destWidth}, {destHeight}")
			cropped_image = mosaic_image.crop(crop_box).resize((destWidth, destHeight), Image.Resampling.BICUBIC)
			
			#Copy out cropped area of large image and save to a tile
			cropped_image.save(output_path)

	print_log(message)
	
	return

def ExportTileAsPFF(img, tile_path):
	uci_output_path = tile_path + ".uci"
	img.pff_file.write(open(tile_path, 'rb').read())
	uci_offset = img.pff_file.tell()

	if os.path.exists(uci_output_path):
		img.pff_file.write(open(uci_output_path, 'rb').read())
		WriteLong(img.pff_file, uci_offset)


	# WriteUnused(img.pff_file, 4)	
	current_offset = img.pff_file.tell()
	img.pff_file.seek(img.offset_table_begin + 8*img.currentTile, os.SEEK_SET)
	WriteLong(img.pff_file, current_offset)

	img.pff_file.seek(0, os.SEEK_END)
	img.pff_file.flush()	
	print_log(f"ExportTileAsPFF: {tile_path},{current_offset},{img.currentTile}")

	return

def CreateDirectory(path):
	print_log(f"CreateDirectory {path}")
	os.makedirs(path,exist_ok=True)
	return
	
def WriteStringToFile(imageProperties, propertiesFileName, file_mode):
	print_log(f"WriteStringToFile{imageProperties}, {propertiesFileName}, {file_mode})")
	with open(propertiesFileName, file_mode) as file_handler:
		file_handler.write(imageProperties)
	return

def MakeTileName(zoomifyLevel, zoomifyX, zoomifyY ):
	tileName = ""
	
	if (9999 < zoomifyLevel):
		tileName += str(math.floor(zoomifyLevel / 10000))
		
	if (999 < zoomifyLevel):
		tileName += str((math.floor(zoomifyLevel / 1000) % 10))
		
	if (99 < zoomifyLevel):
		tileName += str((math.floor(zoomifyLevel / 100) % 10))
	
	if (9 < zoomifyLevel):
		tileName += str((math.floor(zoomifyLevel / 10) % 10))
		
	tileName += str((zoomifyLevel % 10))
	
	tileName += ("-")
	
	if (9999 < zoomifyX):
		tileName += str(math.floor(zoomifyX / 10000))
		
	if (999 < zoomifyX):
		tileName += str((math.floor(zoomifyX / 1000) % 10))
		
	if (99 < zoomifyX):
		tileName += str((math.floor(zoomifyX / 100) % 10))
	
	if (9 < zoomifyX):
		tileName += str((math.floor(zoomifyX / 10) % 10))
		
	tileName += str((zoomifyX % 10))
	
	tileName += ("-")
	
	if (9999 < zoomifyY):
		tileName += str(math.floor(zoomifyY / 10000))
		
	if (999 < zoomifyY):
		tileName += str((math.floor(zoomifyY / 1000) % 10))
		
	if (99 < zoomifyY):
		tileName += str((math.floor(zoomifyY / 100) % 10))
	
	if (9 < zoomifyY):
		tileName += str((math.floor(zoomifyY / 10) % 10))
		
	tileName += str((zoomifyY % 10))
	
	return tileName

def get_colors(uci_data):
	colors = {}
	numpy_colors = []
	print_log("get_colors  " + str(len(uci_data)))

	for card_info in uci_data:
		uci_string = card_info.uci.getCardUCIString()
		language = card_info.uci.language
		# print_log(language)
		if "en" in language:
			year = str(card_info.uci.year)
			publisher = card_info.uci.publisher
			file_name = uci_string + ".jpg"
			cropped_folder_path =os.path.join(my_raw_images_folder,publisher, "Cropped")
			cropped_path = os.path.join(cropped_folder_path, year, file_name)
			if os.path.exists(cropped_path):
				if card_info.color not in colors:
					# print_log("Adding " + card_info.color)
					colors[card_info.color] = ColorObject()
					colors[card_info.color].cards = []
					c_str = card_info.color.split('-')
					colors[card_info.color].color = []
					colors[card_info.color].color.append(int(c_str[0]))
					colors[card_info.color].color.append(int(c_str[1]))
					colors[card_info.color].color.append(int(c_str[2]))
					colors[card_info.color].cards_index = 0
					colors[card_info.color].use_count = 0
					numpy_array = np.array([colors[card_info.color].color[0],colors[card_info.color].color[1],colors[card_info.color].color[2]])
					numpy_colors.append(numpy_array)
					# print_log(card_info.color + " 	added")
			

		# print_log(card_info)
		
				colors[card_info.color].cards.append(uci_string)

	return colors, numpy_colors
async def ExportZoomify(cinter, uci_data, ref_image_path, cropped_folder_path, exportFolderPath):
	
	print_log("ExportZoomify " + exportFolderPath)
	# print_log("generate_mosaic")
	colors, numpy_colors = get_colors(uci_data)
	tree = KDTree(numpy_colors)
	# Load the image
	try:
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
	tileSize = 150
	baseWidth = mosaic_width = original_width * tileSize
	baseHeight = mosaic_height = original_height * tileSize

	try:
		mosaic_image = Image.new('RGB', (mosaic_width, mosaic_height), color = 'black')
		tile_image =  Image.new('RGB', (tileSize, tileSize), color = 'black')
		img.tile_image = tile_image
	except FileNotFoundError:
		print_log("Error: Could not allocate mosaic.")
		return
	print_log("Mosaic allocated.")

	CreateDirectory(exportFolderPath)
	
	# tileSize = 624
	tileName = "TestTile"
	numLevels=0
	pre_alloc_size = 100
	imageWidths = [None] * pre_alloc_size
	imageHeights =  [None] * pre_alloc_size
	xTiles =  [None] * pre_alloc_size
	yTiles =  [None] * pre_alloc_size
	currentWidth = baseWidth
	currentHeight = baseHeight
	numTiles = 0
	if currentWidth == 0 or currentHeight == 0:
		return
	while(currentHeight > tileSize or currentWidth > tileSize):
	
		imageWidths[numLevels] = currentWidth
		imageHeights[numLevels] = currentHeight
		
		xTiles[numLevels] = math.floor((currentWidth + tileSize - 1) / (tileSize))
		yTiles[numLevels] = math.floor((currentHeight + tileSize - 1) / (tileSize))
		
		numTiles += xTiles[numLevels] * yTiles[numLevels]
		
		numLevels = numLevels + 1
		currentHeight /= 2
		currentWidth /= 2

	print_log("Pyramid generated.")
	
	#The zero tile
	imageWidths[numLevels] = currentWidth
	imageHeights[numLevels] = currentHeight
		
	xTiles[numLevels] = math.floor((currentWidth + tileSize - 1) / (tileSize))
	yTiles[numLevels] = math.floor((currentHeight + tileSize - 1) / (tileSize))
	numTiles += xTiles[numLevels] * yTiles[numLevels]
	
	numLevels = numLevels + 1
	
	#alert(numLevels)
	
	
	# tileGroup, tileGroupPath, tileGroupFolder
	# x,y,level
	# zoomifyLevel
	numGroups = math.ceil(numTiles / 256)
	tilesPerGroup = numTiles % 256
	if(tilesPerGroup == 0):
		tilesPerGroup = 256
	
	tileCounter = numTiles
	prevTileCounter = tileCounter
	clearCache = False
	tileRect = TileRect()
	tileRect.top = 0
	tileRect.bottom = 0
	tileRect.left = 0
	tileRect.right = 0
	width = tileSize
	height = tileSize
	percentDone=0
	
	currentTile=0
	currentWidth = baseWidth
	currentHeight = baseHeight
	tileScale = 1	
	
    
	print_log("Writing XML...")
	imageProperties = "<IMAGE_PROPERTIES WIDTH='" + str(baseWidth) + "' HEIGHT='" + str(baseHeight) + "' NUMTILES='" + str(numTiles) + "' NUMIMAGES='1' VERSION='1.8' TILESIZE='" + str(tileSize) + "' />"
	propertiesFileName = os.path.join(exportFolderPath, "ImageProperties.xml")
	WriteStringToFile(imageProperties, propertiesFileName, "w")

	print_log("Writing tiles...")
	for level in range(numLevels):
		await cinter.discord_context.send(f"{cinter.machineName}: Saving Zoomify pyramid level {level} of {numLevels}")

		tileCounter = prevTileCounter -  xTiles[level] * yTiles[level]
		prevTileCounter = tileCounter
		for y in range(yTiles[level]):
			await cinter.discord_context.send(f"{cinter.machineName}: Saving Zoomify pyramid y {y} of {yTiles[level]}")

			for x in range(xTiles[level]):
				time.sleep(0.01)
				tileGroup = math.floor(tileCounter/256)
				tileGroupPath = os.path.join(exportFolderPath,f"TileGroup{str(tileGroup)}")
				CreateDirectory(tileGroupPath)
					
				zoomifyLevel = numLevels - level - 1
				tileName = MakeTileName(zoomifyLevel, x, y )
				print_log(f"Saving tile {tileName}")
				#calc rect and clamp
				width = tileSize
				height = tileSize
				
				tileRect.top=tileSize*y
				tileRect.left=tileSize*x
				tileRect.right=(x+1)*tileSize
				tileRect.bottom=(y+1)*tileSize
				
				tileRect.top = tileScale * tileRect.top
				tileRect.bottom = tileScale * tileRect.bottom
				tileRect.left = tileScale * tileRect.left
				tileRect.right = tileScale * tileRect.right

				if tileRect.left >= baseWidth or tileRect.top >= baseHeight:
					continue

				if(tileRect.right > baseWidth and tileRect.right - baseWidth != tileSize):
					tileRect.right = baseWidth
					
				if(tileRect.bottom > baseHeight and tileRect.bottom - baseHeight != tileSize):
					tileRect.bottom = baseHeight
				
				
				if(x == 0 and y == 0):
					useCache = False
				else:
					useCache = True
				
				is_base = False
				if level == 0:
					is_base = True
				img.level = level
				img.x = x
				img.y = y
				img.currentHeight = currentHeight
				img.currentWidth = currentWidth
				img.numX = xTiles[level]
				img.numY = yTiles[level]
				img.currentTile = currentTile
				img.numTiles = numTiles
				img.mosaic_width = mosaic_width
				img.mosaic_height = mosaic_height
				ExportTileAsImageFile( img, mosaic_image, tileName, tileGroupPath, tileRect, width, height, baseWidth, baseHeight, is_base, clearCache)
				tileCounter += 1
				currentTile += 1
				percentDone = 100*currentTile/numTiles
				
		currentHeight = math.floor(currentHeight/2)
		currentWidth = math.floor(currentWidth/2)
		tileScale *= 2

	
	print_log("Writing PFF...")
	await cinter.discord_context.send(f"{cinter.machineName}: Writing PFF...")

	pff_path = exportFolderPath + ".pff"
	pff_file = open(pff_path, "wb")
	
	#PFF header offsets
	versionOffset = 4
	tileSizeOffset = 100
	headersOffset = 4
	tileCountOffset = 4
	baseWidthOffset = 924
	baseHeightOffset = 0

	headersSize = 4

	WriteUnused(pff_file,versionOffset)
	WriteInteger(pff_file,106)

	WriteUnused(pff_file,tileSizeOffset)
	WriteInteger(pff_file,tileSize)

	WriteUnused(pff_file,headersOffset)
	WriteInteger(pff_file,headersSize)

	WriteUnused(pff_file,tileCountOffset)
	WriteInteger(pff_file,numTiles)
	
	WriteUnused(pff_file,baseWidthOffset)
	WriteInteger(pff_file,baseWidth)

	WriteUnused(pff_file,baseHeightOffset)
	WriteInteger(pff_file,baseHeight)

	WriteUnused(pff_file,headersSize)

	img.offset_table_begin = pff_file.tell()

	offset_table_size = 8 * (numTiles)
	WriteUnused(pff_file,offset_table_size)
	img.pff_file = pff_file

	tileCounter = numTiles
	prevTileCounter = tileCounter
	clearCache = False
	tileRect = TileRect()
	tileRect.top = 0
	tileRect.bottom = 0
	tileRect.left = 0
	tileRect.right = 0
	width = tileSize
	height = tileSize
	percentDone=0
	
	currentTile=0
	currentWidth = baseWidth
	currentHeight = baseHeight
	tileScale = 1	

	for level in range(numLevels):
		tileCounter = prevTileCounter -  xTiles[level] * yTiles[level]
		prevTileCounter = tileCounter
		tilecount = yTiles[level] * xTiles[level]
		print_log(tilecount) 
		await cinter.discord_context.send(f"{cinter.machineName}: {tilecount}")
		for y in range(yTiles[level]):
			for x in range(xTiles[level]):
				tileGroup = math.floor(tileCounter/256)
				tileGroupPath = os.path.join(exportFolderPath,f"TileGroup{str(tileGroup)}")
				# CreateDirectory(tileGroupPath)
					
				zoomifyLevel = numLevels - level - 1
				tileName = MakeTileName(zoomifyLevel, x, y )
				tilePath =  os.path.join(tileGroupPath,f"{tileName}.jpg")
				tilePath =  os.path.join(tileGroupPath,f"{tileName}.jpg")
				# zoomifyLevel = numLevels - level - 1
				# print_log(f"Saving tile {tileName}")
				
				img.level = zoomifyLevel
				img.x = x
				img.y = y
				img.currentHeight = currentHeight
				img.currentWidth = currentWidth
				img.numX = xTiles[zoomifyLevel]
				img.numY = yTiles[zoomifyLevel]
				img.currentTile = currentTile
				img.numTiles = numTiles
				ExportTileAsPFF(img, tilePath)

				tileCounter += 1
				currentTile += 1
				percentDone = 100*currentTile/numTiles
				


	# img.pff_file.seek(0, os.SEEK_END)  # Seek to the end of the file
	# current_offset = img.pff_file.tell()
	# print_log(current_offset)
	# img.pff_file.seek(img.offset_table_begin + 8*img.currentTile, os.SEEK_SET)
	# WriteLong(img.pff_file, current_offset)

	#One last call to clear the cache - App now knows we're done
	# clearCache = True
	# ExportTileAsImageFile( img, mosaic_image, tileName, tileGroupPath, tileRect, width, height, baseWidth, baseHeight, False, clearCache)
	
	print_log("Writing mosaic...")
	# await cinter.discord_context.send(f"{cinter.machineName}: Writing JPG...")
	output_path = exportFolderPath + ".jpg"
	mosaic_image.save(output_path)
	
	# Ensure the directory exists before attempting to remove it
	if os.path.exists(exportFolderPath) and os.path.isdir(exportFolderPath):
		try:
			shutil.rmtree(exportFolderPath)
		except OSError as e:
			print_log(f"Error: {exportFolderPath} : {e.strerror}")
	else:
		print_log(f"Directory '{exportFolderPath}' does not exist or is not a directory.")

	print_log("Mosaic generated. Zoomify export complete.")
	await cinter.discord_context.send(f"{cinter.machineName}: Mosaic generated. Zoomify export complete.")
	
class ColorObject(object):
    pass

async def caclulate_image_color(cinter, card_info, card_folder):
	card_file_name = card_info.card_file_name
	# download image uri and save to set folder using card UCI
	# os.makedirs(card_folder,exist_ok=True)
	image_path = os.path.join(card_folder,card_file_name)
	print_log("Calculating " + image_path)
	if os.path.exists(image_path) and os.path.isfile(image_path):
		# print_log("Calculating " + image_path)
		image = Image.open(image_path)
		new_size = (1, 1) # Example: 300 pixels wide, 200 pixels high    new_size = (300, 200) # Example: 300 pixels wide, 200 pixels high
		resized_image = image.resize(new_size)
		color = resized_image.getpixel((0, 0))
		if isinstance(color,int):
			r = color
			g = color
			b = color
		else:
			r, g, b = color
		color = f"{r}-{g}-{b}"
		return color
	return "0-0-0"

async def caclulate_image_colors(cinter, uci_data, card_folder, uri_index):
	# UCI data is loaded from "source"
	# Download any missing images into a "cache" area
	print_log("caclulate_image_colors")
	colors = []
	uci_data_new = []
	r = 0
	g = 0
	b = 0
	for card_info in uci_data:
		color = await caclulate_image_color(cinter, card_info, card_folder)
		print_log(f"color: {color}")
		colors.append(color)
		card_info.color = color
		uci_data_new.append(card_info)

	
	print_log("caclulate_image_colors done")
	return uci_data_new


def find_color(colors_in, tree, numpy_colors, color_to_find ):
	file_name = ""
	saved_color = "0-0-0"
	use_scipy = True
	if use_scipy:
		k = 50
		distances, indices = tree.query(color_to_find, k=k)
		random_number = random.randint(0, len(indices)-1)
		found_color = numpy_colors[indices[random_number]]
		saved_color = str(round(float(found_color[0]))) + "-" + str(round(float(found_color[1]))) + '-' + str(round(float(found_color[2])))
		
	colors_in[saved_color].use_count = colors_in[saved_color].use_count + 1
	#pick one of the cards
	random_number = random.randint(0, len(colors_in[saved_color].cards)-1)
	uci_string = colors_in[saved_color].cards[random_number]
	
	return uci_string  

async def crop_image(cinter, card_info,cropped_folder,image_folder):
	print_log(f"crop_image {card_info.card_file_name}")

	# Source-registry UCIs encode the canonical image directory in set_code.
	# Do not use uci.year here: source-registry rows may leave that legacy
	# property at 0 even though set_code begins with the real YYYY value.
	uci = card_info.uci
	set_fragment = str(getattr(uci, "set_code", "") or "").strip()
	if getattr(uci, "is_source_registry_uci", False):
		if len(set_fragment) < 5 or not set_fragment[:4].isdigit():
			raise ValueError(
				f"Source-registry UCI does not encode YYYY+set: "
				f"{uci.getCardUCIString()!r}"
			)
		year = set_fragment[:4]
		set_code = set_fragment[4:]
		if uci.type_code == "YGDB":
			relative_dir = year
		elif uci.type_code in {"SCRY", "PTCG"}:
			relative_dir = os.path.join(year, set_code)
		else:
			raise ValueError(f"Unsupported source-registry type: {uci.type_code!r}")
	else:
		relative_dir = str(uci.year)

	cropped_dir = os.path.join(cropped_folder, relative_dir)
	cropped_path = os.path.join(cropped_dir, card_info.card_file_name)
	if os.path.exists(cropped_path):
		return
	os.makedirs(cropped_dir, exist_ok=True)
	image_path = os.path.join(image_folder, relative_dir, card_info.card_file_name)
	image = Image.open(image_path)
	w, h = image.size
	x0 = 135 * w / 600
	y0 = 120 * h / 825
	x1 = (150 + 260) * w / 600
	y1 = (120 + 260) * h / 825
	crop_box = (x0,y0,x1,y1) 
	cropped_img = image.crop(crop_box)
	new_size = (600,600) # Example: 600 pixels wide, 600 pixels high    
	resized_image = cropped_img.resize(new_size)
	if resized_image.mode in ("RGBA", "P"):
		resized_image = resized_image.convert("RGB")
	print_log(f"Cropped {card_info.card_file_name} at {crop_box}")
	resized_image.save(cropped_path)
