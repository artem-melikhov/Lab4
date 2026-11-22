.text
.global _start
.extern read_int, print_int
_start:
    call read_int
    bne r2, r0, prime_invalid
    mov r8, r1
    li r5, 1
    blt r8, r5, prime_invalid
    beq r8, r5, prime_composite
    li r5, 2
    beq r8, r5, prime_yes
    remu r6, r8, r5
    beq r6, r0, prime_composite
    li r9, 3
prime_loop:
    divu r5, r8, r9
    bltu r5, r9, prime_yes
    remu r6, r8, r9
    beq r6, r0, prime_composite
    addi r9, r9, 2
    j prime_loop
prime_yes:
    li r1, 1
    j prime_print
prime_composite:
    li r1, 0
    j prime_print
prime_invalid:
    li r1, -1
prime_print:
    call print_int
    halt
