      * Header record (padded to the data record length). EXTRACT-TYPE: F full snapshot, D delta.
       01  POSTTRAN-HEADER.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  FILE-ID                PIC X(8).           *> pos 2-9
           05  BUSINESS-DATE          PIC 9(8).           *> pos 10-17
           05  EXTRACT-TYPE           PIC X(1).           *> pos 18-18
           05  CREATED-TS             PIC 9(14).          *> pos 19-32

      * Moustache Bank core banking extract - generated from generators/banking/fixed_width.py.
      * ASCII, one record per line, every line 125 characters. Record types: H header, D data, T trailer.
      * Schema v1: unsigned AMOUNT, DR-CR = D debit / C credit.
      * TXN-CODE: 1001 payroll credit, 1002 deposit, 1003 transfer in, 1004 interest, 1005 wire in,
      * 1006 wire return, 1007 card refund, 1008 card settlement deposit, 2001 card purchase, 2002 ATM,
      * 2003 ACH debit, 2004 transfer out, 2005 fee, 2006 wire out, 2007 payroll debit.
       01  POSTTRAN-DATA-V1.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  ACCT-NO                PIC X(12).          *> pos 2-13
           05  POST-DATE              PIC 9(8).           *> pos 14-21
           05  VALUE-DATE             PIC 9(8).           *> pos 22-29
           05  TXN-CODE               PIC X(4).           *> pos 30-33
           05  DR-CR                  PIC X(1).           *> pos 34-34
           05  AMOUNT                 PIC 9(11)V99.       *> pos 35-47
           05  DESCRIPTION            PIC X(30).          *> pos 48-77
           05  REFERENCE              PIC X(36).          *> pos 78-113
           05  CHANNEL                PIC X(3).           *> pos 114-116
           05  SEQ-NO                 PIC 9(9).           *> pos 117-125

      * Schema v2: DR-CR removed, AMOUNT signed (overpunch), negative = debit.
       01  POSTTRAN-DATA-V2.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  ACCT-NO                PIC X(12).          *> pos 2-13
           05  POST-DATE              PIC 9(8).           *> pos 14-21
           05  VALUE-DATE             PIC 9(8).           *> pos 22-29
           05  TXN-CODE               PIC X(4).           *> pos 30-33
           05  AMOUNT                 PIC S9(11)V99.      *> pos 34-46
           05  DESCRIPTION            PIC X(30).          *> pos 47-76
           05  REFERENCE              PIC X(36).          *> pos 77-112
           05  CHANNEL                PIC X(3).           *> pos 113-115
           05  SEQ-NO                 PIC 9(9).           *> pos 116-124

      * Trailer record: number of D records, control totals of debits and credits.
       01  POSTTRAN-TRAILER.
           05  REC-TYPE               PIC X(1).           *> pos 1-1
           05  RECORD-COUNT           PIC 9(9).           *> pos 2-10
           05  TOTAL-DEBITS           PIC 9(13)V99.       *> pos 11-25
           05  TOTAL-CREDITS          PIC 9(13)V99.       *> pos 26-40
