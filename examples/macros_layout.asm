.equ ENABLED, 1
.macro emit value
%%again:
    li r5, \value
    out r5, 1
    beq r0, r0, %%end
%%end:
.endm

.text
.global _start
_start:
.if ENABLED
    emit 'A'
.else
    emit 'X'
.endif
.if 0
    emit 'Y'
.else
.if ENABLED
    emit 'B'
.else
    emit 'Z'
.endif
.endif
    halt

.data
.byte 'Z', -1
.org 0x10
message:
.asciz "A;B,\"\\\n"
.align 4
pointer:
.word message + 1, _start

.bss
.org 4
.align 8
scratch:
.space 8
