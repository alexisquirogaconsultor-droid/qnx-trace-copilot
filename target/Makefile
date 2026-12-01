# Cross-compile only when the QNX SDP environment is loaded
#   source ~/qnx800/qnxsdp-env.sh
#   make
#
# This Makefile refuses to use host gcc, so a Linux binary is never
# mistaken for a QNX target binary.

PROGRAMS = priority_inversion missed_deadline ipc_deadlock ipc_prio_inversion slow_resmgr pulse_drop
CFLAGS = -Wall -Wextra -O2
# pthreads are in libc on QNX; -lpthread is not provided

ifeq ($(QNX_HOST),)
all:
	@echo "QNX SDP is not in the environment (QNX_HOST is unset)."
	@echo "source ~/qnx800/qnxsdp-env.sh and rerun make. Not building with host gcc."
	@exit 1
else
CC = qcc
all: $(PROGRAMS)
endif

priority_inversion: priority_inversion.c
	$(CC) $(CFLAGS) -o $@ $<

missed_deadline: missed_deadline.c
	$(CC) $(CFLAGS) -o $@ $<

ipc_deadlock ipc_prio_inversion slow_resmgr pulse_drop: %: %.c qtc_demo.h
	$(CC) $(CFLAGS) -o $@ $<

clean:
	rm -f $(PROGRAMS)

.PHONY: all clean
