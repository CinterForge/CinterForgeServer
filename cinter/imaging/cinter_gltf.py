#!/usr/bin/python3

import os
import os.path
from os.path import dirname, abspath
import time
import argparse

# URLs and paths     
# pip install requests-file
import requests
import urllib.request
import pathlib
import shutil
import json

#Excel
#pip install openpyxl 
from openpyxl import load_workbook
from openpyxl import Workbook
import csv

#GLTF
#pip install pygltflib
from pygltflib import GLTF2
from pygltflib.utils import Image
from pygltflib.utils import ImageFormat
from pygltflib.utils import BufferFormat
from pygltflib.utils import BufferView
from pygltflib.utils import Buffer

#Default data location - external hard drive
my_data_folder =  os.path.expanduser("~/CIIData/")

# External Drive
my_registry_folder = my_data_folder + "Registry"
my_prep_folder = my_data_folder + "RegistryImages"
my_sheets_output_folder = my_data_folder + "RegistryXLSX"
my_raw_images_folder = my_data_folder + "RawImages"
my_data_folder = my_data_folder + "RawData"
my_database_folder = my_data_folder + "Database"

# GLTF and Assets
my_gltf_path = os.path.join(os.path.dirname(os.path.realpath(__file__)),"assets")
my_card_gltf = os.path.join(my_gltf_path , "card.gltf")
my_card_bin = os.path.join(my_gltf_path , "card.bin")
my_front_image = os.path.join(my_gltf_path , "frontImage.jpg")
my_back_image = os.path.join(my_gltf_path , "backImage.jpg")

class CinterGLTF:
  # The __init__ method is the constructor. It's called automatically
  # when a new object (instance) of the class is created.
  # 'self' refers to the instance of the class being created.
  def __init__(self):
    #gltf initialization
    self.gltf = None
    self.gltf_buffer_views = []
    self.gltf.images.clear()
    self.gltf_image1 = Image()
    self.gltf_image1.uri = "frontImage.jpg"
    self.gltf_image1.name = ""  # optional file name, if not provided, the image files will be called "0.png", "1.png"
    self.gltf_image2 = Image()
    self.gltf_image2.uri = "backImage.jpg"
    self.gltf_image2.name = ""  # optional file name, if not provided, the image files will be called "0.png", "1.png"
    #  gltf_image1.mimeType='image/jpeg'
    self.gltf.images.append(self.gltf_image1)
    self.gltf.images.append(self.gltf_image2)

  def load(self):
    self.gltf = GLTF2().load(my_card_gltf)
    #  gltf_images = []
    for view in self.gltf.bufferViews:
      self.gltf_buffer_views.append(view)


  def add_image(self, card_file):
    gltf_image_temp = Image()
    gltf_image_temp.uri = card_file
    gltf_image_temp.name = ""  # optional file name, if not provided, the image files will be called "0.png", "1.png"
    self.gltf.images.append(gltf_image_temp)
    
  def generate_gltf(self, set_uci, set_path, set_path_final):
    glb_file = set_uci + ".glb"
    gltf_file = set_uci + ".gltf"
    bin_file = set_uci + ".bin"

    #old files - clean up
    bin_path = os.path.join(set_path,bin_file)
    card_bin_path = os.path.join(set_path,"card.bin")
    front_image_path = os.path.join(set_path,"frontImage.jpg")
    back_image_path = os.path.join(set_path,"backImage.jpg")
    gltf_path = os.path.join(set_path,gltf_file)

    if os.path.exists(bin_path): os.remove(bin_path)
    if os.path.exists(card_bin_path): os.remove(card_bin_path)
    if os.path.exists(front_image_path): os.remove(front_image_path)
    if os.path.exists(back_image_path): os.remove(back_image_path)
    if os.path.exists(gltf_path): os.remove(gltf_path)

  
    #set the paths for the assets we are writing/copying
    bin_path = os.path.join(set_path_final,bin_file)
    card_bin_path = os.path.join(set_path_final,"card.bin")
    front_image_path = os.path.join(set_path_final,"frontImage.jpg")
    back_image_path = os.path.join(set_path_final,"backImage.jpg")
    gltf_path = os.path.join(set_path_final,gltf_file)

    # Template - deleting old and replacing every time for now
    if os.path.exists(card_bin_path): os.remove(card_bin_path)
    if os.path.exists(front_image_path): os.remove(front_image_path)
    if os.path.exists(back_image_path): os.remove(back_image_path)
    shutil.copyfile(my_card_bin, card_bin_path)
    shutil.copyfile(my_front_image, front_image_path)
    shutil.copyfile(my_back_image, back_image_path)


    #Save GLTF
    self.gltf.save(gltf_path)  
    saved_bin = self.gltf.buffers[0]
    self.gltf.buffers.clear()
    self.gltf.bufferViews.clear()
    for view in self.gltf_buffer_views:
      self.gltf.bufferViews.append(view)
    self.gltf.buffers.append(saved_bin)
    new_bin = Buffer()
    new_bin.uri = bin_file
    if os.path.exists(bin_path):
      os.remove(bin_path)


    #load in each image and pack into images bin
    image_index = 0
    for image in self.gltf.images:
      if "backImage.jpg" in image.uri:
        continue
      if "frontImage.jpg" in image.uri:
        continue
      
      #Load
      image_path = os.path.join(set_path,image.uri)
      image_file = open(image_path, 'rb')
      image_data = image_file.read()
      image_file.close()

      #Pack
      binfile = open(bin_path, 'ab')
      begin_byte = binfile.tell()
      binfile.write(image_data)
      end_byte = binfile.tell()
      binfile.close()
      new_bin.byteLength = end_byte-begin_byte
      
      # #Create BufferView
      # bufferView = BufferView()
      # bufferView.buffer = 1
      # bufferView.byteOffset = begin_byte
      # bufferView.byteLength = end_byte-begin_byte
      # gltf.bufferViews.append(bufferView)

      # // http://localhost:8080/c?0/321774/TCG.1993.WIZC.MNCEI.001.1.jpg
      image.uri = str(begin_byte) + "/" + str(end_byte-begin_byte) + "/" + image.uri
      image_index = image_index + 1
    
    # Add images bin to scene and export again
    # gltf.buffers.append(new_bin)
    if os.path.exists(gltf_path):
      os.remove(gltf_path)
    self.gltf.save(gltf_path) 
    self.gltf.images.clear()
    self.gltf.images.append(self.gltf_image1)
    self.gltf.images.append(self.gltf_image2)
