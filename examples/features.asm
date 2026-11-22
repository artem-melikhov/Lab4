; Демонстрация макросов, условий, .org и изменения соседних байтов
.equ ENABLED, 1
.macro emit_text address
    la r1, \address
    call puts
    j %%done
%%done:
.endm

.text
.org 4
.global _start
.extern puts
_start:
.if ENABLED
    emit_text first
.else
    emit_text ignored
.endif
.if 0
    emit_text ignored
.else
.if ENABLED
    emit_text second
.endif
.endif
    la r8, byte_word
    ldb r9, [r8]
    ldb r10, [r8 + 1]
    li r1, 0x7e
byte_store:
    stb r1, [r8 + 1]
    ldw r11, [r8]
    halt

.data
.org 4
first:
.asciz "A"
second:
.asciz "B\n"
.align 4
byte_word:
.word 0x44332211
