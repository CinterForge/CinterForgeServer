#!/usr/bin/env python3
"""Shared deterministic Interactive Fiction puzzle mechanics."""
from .base import PuzzleAdvice, PuzzleDefinition, PuzzleRuntimeContext
from .registry import PUZZLE_DEFINITIONS, advise_puzzles, get_puzzle_definition
__all__ = ["PuzzleAdvice", "PuzzleDefinition", "PuzzleRuntimeContext", "PUZZLE_DEFINITIONS", "advise_puzzles", "get_puzzle_definition"]
