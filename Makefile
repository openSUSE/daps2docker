# Makefile for daps2docker
#
# Copyright (C) 2018 SUSE Linux GmbH
#
# Author:
# Stefan Knorr <sknorr@suse.de>
#

# project version number
VERSION       := 0.29.0

ifndef PREFIX_BIN
  PREFIX := /usr/bin
endif
ifndef PREFIX_EXTRA
  PREFIX := /usr/share
endif

SHELL         := /bin/bash
PACKAGE       := daps2docker

CDIR          := $(shell pwd)
BUILD_DIR     := build
CBUILD_DIR    := $(CDIR)/$(BUILD_DIR)
EXECS         := daps2docker.sh d2d_runner.sh daps2docker-common
CONFIG        := config
FILES         := $(EXECS) $(CONFIG) pyproject.toml README.md LICENSE
SOURCES       := $(addprefix $(BUILD_DIR)/,$(FILES)) $(BUILD_DIR)/src


.PHONY: all dist clean
all: dist

build/%: % $(BUILD_DIR)
	cp $< $@

$(BUILD_DIR)/src: src $(BUILD_DIR)
	mkdir -p $@/daps2docker
	cp src/daps2docker/*.py $@/daps2docker/

$(INSTALL_DIR) $(BUILD_DIR):
	@mkdir -p $@

dist: $(SOURCES)
	@tar cfjhP $(PACKAGE)-$(VERSION).tar.bz2 \
	  --transform 's:^$(CBUILD_DIR):$(PACKAGE)-$(VERSION):' \
	  $(CBUILD_DIR)
	@echo "Successfully created $(PACKAGE)-$(VERSION).tar.bz2"


clean:
	@rm -rf $(BUILD_DIR) 2> /dev/null || echo
	@rm $(PACKAGE)-*.tar.bz2 2> /dev/null || echo
	@echo "All deleted."
