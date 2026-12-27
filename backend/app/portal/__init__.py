"""Portail web : un seul site, un ZLCompta séparé par cabinet.

Chaque cabinet garde le même logiciel que sur un serveur à lui : son processus, sa base, ses pièces, ses clés et ses
sauvegardes, dans son propre dossier. Le portail ne fait que diriger chaque navigateur vers son cabinet. Il ne lit jamais
une base de cabinet : il demande seulement la liste des personnes qui y ont accès.
"""
